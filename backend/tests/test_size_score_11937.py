"""Unit and SQLite DB integration tests for #11937 ``how_big_is_this`` v1."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy import event as sa_event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.main import app
from app.models.models import Base, Event, FuturesMarket, OddsSnapshot, Sport, Team
from app.routes import admin_ranking_eval
from app.services import get_db
from app.utils.size_score import (
    GameSizeSignals,
    MarketSizeSignals,
    TeamSizeSignals,
    build_size_report,
    compute_game_size_scores,
    compute_team_size_scores_30d,
    how_big_is_this,
    load_linked_prediction_venues,
    load_pregame_bookmaker_counts,
    size_band_from_score,
)
from app.utils.surface_rank import (
    GameSizeSignals as SurfaceGameSizeSignals,
    MarketSizeSignals as SurfaceMarketSizeSignals,
    TeamSizeSignals as SurfaceTeamSizeSignals,
    how_big_is_this as surface_how_big_is_this,
    size_band_from_score as surface_size_band_from_score,
)


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "TEXT"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "TEXT"


NOW = datetime(2027, 3, 15, 18, 0, 0, tzinfo=timezone.utc)


class _AsyncShim:
    """Async surface over a sync SQLAlchemy Session (no aiosqlite in sandbox)."""

    def __init__(self, session: Session):
        self._s = session

    async def execute(self, statement, *a, **k):
        return self._s.execute(statement, *a, **k)

    def add(self, obj):
        self._s.add(obj)

    async def commit(self):
        self._s.commit()

    async def flush(self):
        self._s.flush()


def _new_sqlite_session() -> tuple[Session, dict[str, Sport]]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[
            Sport.__table__,
            Team.__table__,
            Event.__table__,
            OddsSnapshot.__table__,
            FuturesMarket.__table__,
        ],
    )
    session = Session(engine, expire_on_commit=False)

    @sa_event.listens_for(session, "loaded_as_persistent")
    def _reattach_utc(_sess, instance):  # pragma: no cover - test rail
        for attr, value in list(instance.__dict__.items()):
            if isinstance(value, datetime) and value.tzinfo is None:
                instance.__dict__[attr] = value.replace(tzinfo=timezone.utc)

    sports = {
        "nfl": Sport(key="americanfootball_nfl", name="NFL"),
        "nba": Sport(key="basketball_nba", name="NBA"),
        "nhl": Sport(key="icehockey_nhl", name="NHL"),
        "ncaab": Sport(key="basketball_ncaab", name="NCAAB"),
        "ahl": Sport(key="icehockey_ahl", name="AHL"),
    }
    session.add_all(sports.values())
    session.flush()
    return session, sports


class TestHowBigIsThisPure:
    def test_surface_rank_reexports_match_canonical_helpers(self):
        assert surface_how_big_is_this is how_big_is_this
        assert surface_size_band_from_score is size_band_from_score
        assert SurfaceGameSizeSignals is GameSizeSignals
        assert SurfaceTeamSizeSignals is TeamSizeSignals
        assert SurfaceMarketSizeSignals is MarketSizeSignals

    def test_game_ordering_and_uconn_gonzaga_above_small_college(self):
        nfl_live = how_big_is_this(
            GameSizeSignals(
                sport_key="americanfootball_nfl",
                pregame_bookmaker_count=23,
                has_kalshi=True,
                has_polymarket=True,
                has_espn=True,
                home_team="San Francisco 49ers",
                away_team="Seattle Seahawks",
            ),
            kind="game",
        )
        nba_no_espn = how_big_is_this(
            GameSizeSignals(
                sport_key="basketball_nba",
                pregame_bookmaker_count=21,
                has_kalshi=True,
                has_polymarket=True,
                has_espn=False,
                home_team="Boston Celtics",
                away_team="Los Angeles Lakers",
            ),
            kind="game",
        )
        nhl_max = how_big_is_this(
            GameSizeSignals(
                sport_key="icehockey_nhl",
                pregame_bookmaker_count=22,
                has_kalshi=True,
                has_polymarket=True,
                has_espn=True,
                home_team="Boston Bruins",
                away_team="New York Rangers",
            ),
            kind="game",
        )
        uconn = how_big_is_this(
            GameSizeSignals(
                sport_key="basketball_ncaab",
                pregame_bookmaker_count=18,
                has_kalshi=False,
                has_polymarket=False,
                has_espn=True,
                home_team="UConn Huskies",
                away_team="Rider Broncs",
            ),
            kind="game",
        )
        gonzaga = how_big_is_this(
            GameSizeSignals(
                sport_key="basketball_ncaab",
                pregame_bookmaker_count=19,
                has_kalshi=False,
                has_polymarket=True,
                has_espn=True,
                home_team="Gonzaga Bulldogs",
                away_team="Baylor Bears",
            ),
            kind="game",
        )
        small_college_dual = how_big_is_this(
            GameSizeSignals(
                sport_key="basketball_ncaab",
                pregame_bookmaker_count=18,
                has_kalshi=True,
                has_polymarket=True,
                has_espn=False,
                home_team="Texas State Bobcats",
                away_team="Nicholls St Colonels",
            ),
            kind="game",
        )
        small_college = how_big_is_this(
            GameSizeSignals(
                sport_key="basketball_ncaab",
                pregame_bookmaker_count=17,
                has_kalshi=False,
                has_polymarket=True,
                has_espn=False,
                home_team="Fairleigh Dickinson Knights",
                away_team="Binghamton Bearcats",
            ),
            kind="game",
        )
        ahl = how_big_is_this(
            GameSizeSignals(
                sport_key="icehockey_ahl",
                pregame_bookmaker_count=1,
                has_kalshi=False,
                has_polymarket=False,
                has_espn=False,
                home_team="Toronto Marlies",
                away_team="Rochester Americans",
            ),
            kind="game",
        )
        argentina_soccer = how_big_is_this(
            GameSizeSignals(
                sport_key="soccer_argentina_primera_division",
                pregame_bookmaker_count=1,
                has_kalshi=False,
                has_polymarket=True,
                has_espn=False,
                home_team="Boca Juniors",
                away_team="Gimnasia La Plata",
            ),
            kind="game",
        )

        assert nfl_live == 100.0
        assert nba_no_espn > nhl_max
        assert size_band_from_score(nba_no_espn) == 5
        assert size_band_from_score(nhl_max) == 4
        # Both UConn and Gonzaga land above small colleges on the unified scale.
        assert size_band_from_score(uconn) == 3
        assert size_band_from_score(gonzaga) == 3
        assert size_band_from_score(small_college_dual) == 2
        assert size_band_from_score(small_college) == 2
        assert (
            gonzaga > uconn > small_college_dual > small_college > argentina_soccer > ahl >= 0.0
        )

    def test_market_volume_and_source_count_bounds_and_24h_rescue(self):
        mega = how_big_is_this(
            MarketSizeSignals(volume=150_000_000, source_count=3),
            kind="market",
        )
        dual = how_big_is_this(
            MarketSizeSignals(volume=10_000_000, source_count=2),
            kind="market",
        )
        mid = how_big_is_this(
            MarketSizeSignals(volume=100_000, source_count=1),
            kind="market",
        )
        low_volume_rescued_24h = how_big_is_this(
            MarketSizeSignals(volume=None, volume_24h=25_000, source_count=1),
            kind="market",
        )
        empty = how_big_is_this(
            MarketSizeSignals(volume=None, volume_24h=None, source_count=0),
            kind="market",
        )

        assert mega == 100.0
        assert empty == 0.0
        assert mega > dual > mid > 0.0
        assert low_volume_rescued_24h > mid

    def test_team_size_is_median_and_empty_is_zero(self):
        assert how_big_is_this(TeamSizeSignals(game_sizes=()), kind="team") == 0.0
        assert (
            how_big_is_this(
                TeamSizeSignals(game_sizes=[42.0, 44.0, 45.0, 46.0, 91.0]),
                kind="team",
            )
            == 45.0
        )
        assert (
            how_big_is_this(
                {"volume": 1000, "source_count": 2},
                kind="market",
            )
            == 42.0
        )


class TestHowBigIsThisStoredDb:
    async def test_pregame_bookmaker_count_ignores_live_shrinkage_and_live_only_books(self):
        session, sports = _new_sqlite_session()
        db = _AsyncShim(session)

        kickoff = NOW - timedelta(hours=2)
        nfl_game = Event(
            sport_id=sports["nfl"].id,
            home_team_name="Los Angeles Chargers",
            away_team_name="New England Patriots",
            commence_time=kickoff,
            status="live",
            win_probability_sources={"betting": 0.99, "kalshi": 0.99, "polymarket": 0.99, "espn": 0.99},
            espn_win_prob_home=0.99,
        )
        session.add(nfl_game)
        session.flush()

        # 20 distinct books posted pregame snapshots before kickoff; only 2 still
        # post live after kickoff, plus 1 live-only book that must NOT count pregame.
        for idx in range(20):
            session.add(
                OddsSnapshot(
                    event_id=nfl_game.id,
                    bookmaker=f"book_{idx:02d}",
                    captured_at=kickoff - timedelta(minutes=30 - idx),
                    home_win_probability=0.60,
                    away_win_probability=0.40,
                )
            )
        for idx in range(2):
            session.add(
                OddsSnapshot(
                    event_id=nfl_game.id,
                    bookmaker=f"book_{idx:02d}",
                    captured_at=kickoff + timedelta(hours=1),
                    home_win_probability=0.99,
                    away_win_probability=0.01,
                )
            )
        session.add(
            OddsSnapshot(
                event_id=nfl_game.id,
                bookmaker="live_only_book",
                captured_at=kickoff + timedelta(minutes=45),
                home_win_probability=0.98,
                away_win_probability=0.02,
            )
        )
        session.commit()

        counts = await load_pregame_bookmaker_counts(db, [nfl_game.id])
        assert counts[nfl_game.id] == 20

        scores = await compute_game_size_scores(db, [nfl_game])
        expected = how_big_is_this(
            GameSizeSignals(
                sport_key="americanfootball_nfl",
                pregame_bookmaker_count=20,
                has_kalshi=True,
                has_polymarket=True,
                has_espn=True,
                home_team="Los Angeles Chargers",
                away_team="New England Patriots",
            ),
            kind="game",
        )
        assert scores[nfl_game.id] == expected
        assert size_band_from_score(scores[nfl_game.id]) == 5

    async def test_linked_futures_markets_credit_dual_venues_when_wps_sparse(self):
        session, sports = _new_sqlite_session()
        db = _AsyncShim(session)

        ev = Event(
            sport_id=sports["nba"].id,
            home_team_name="New York Knicks",
            away_team_name="Atlanta Hawks",
            commence_time=NOW - timedelta(hours=1),
            status="completed",
            win_probability_sources={"betting": 0.72, "espn": 0.74},
            espn_win_prob_home=0.74,
        )
        session.add(ev)
        session.flush()
        session.add_all(
            [
                FuturesMarket(
                    source="kalshi",
                    external_id="KXNBAGAME-27MAR15-ATLNYK",
                    name="Atlanta at New York Winner?",
                    event_id=ev.id,
                ),
                FuturesMarket(
                    source="polymarket",
                    external_id="poly-nba-atl-nyk-27",
                    name="Hawks vs. Knicks",
                    event_id=ev.id,
                ),
            ]
        )
        session.commit()

        venues = await load_linked_prediction_venues(db, [ev.id])
        assert venues[ev.id] == {"kalshi", "polymarket"}

        scores = await compute_game_size_scores(db, [ev])
        expected = how_big_is_this(
            GameSizeSignals(
                sport_key="basketball_nba",
                pregame_bookmaker_count=0,
                has_kalshi=True,
                has_polymarket=True,
                has_espn=True,
                home_team="New York Knicks",
                away_team="Atlanta Hawks",
            ),
            kind="game",
        )
        assert scores[ev.id] == expected

    async def test_team_size_30d_median_excludes_games_older_than_30_days(self):
        session, sports = _new_sqlite_session()
        db = _AsyncShim(session)

        uconn = Team(name="UConn Huskies", sport_id=sports["ncaab"].id)
        rider = Team(name="Rider Broncs", sport_id=sports["ncaab"].id)
        ahl_team = Team(name="Toronto Marlies", sport_id=sports["ahl"].id)
        session.add_all([uconn, rider, ahl_team])
        session.flush()

        # Recent 3 games for UConn in last 30 days (all with ESPN -> >= 40)
        recent_scores: list[float] = []
        for day_offset, books in ((5, 18), (12, 19), (25, 20)):
            ct = NOW - timedelta(days=day_offset)
            g = Event(
                sport_id=sports["ncaab"].id,
                home_team_id=uconn.id,
                away_team_id=rider.id,
                home_team_name=uconn.name,
                away_team_name=rider.name,
                commence_time=ct,
                status="completed",
                win_probability_sources={"espn": 0.85, "polymarket": 0.84},
                espn_win_prob_home=0.85,
            )
            session.add(g)
            session.flush()
            for bi in range(books):
                session.add(
                    OddsSnapshot(
                        event_id=g.id,
                        bookmaker=f"bk_{bi}",
                        captured_at=ct - timedelta(minutes=15),
                        home_win_probability=0.84,
                        away_win_probability=0.16,
                    )
                )
            recent_scores.append(
                how_big_is_this(
                    GameSizeSignals(
                        sport_key="basketball_ncaab",
                        pregame_bookmaker_count=books,
                        has_kalshi=False,
                        has_polymarket=True,
                        has_espn=True,
                        home_team=uconn.name,
                        away_team=rider.name,
                    ),
                    kind="game",
                )
            )

        # Old 45-day game for UConn (must be ignored by the 30-day window)
        old_ct = NOW - timedelta(days=45)
        old_g = Event(
            sport_id=sports["ncaab"].id,
            home_team_id=uconn.id,
            away_team_id=rider.id,
            home_team_name=uconn.name,
            away_team_name=rider.name,
            commence_time=old_ct,
            status="completed",
        )
        session.add(old_g)

        # Small-college game for Rider (lowers Rider's median below UConn's)
        rider_small = Event(
            sport_id=sports["ncaab"].id,
            away_team_id=rider.id,
            home_team_name="Monmouth Hawks",
            away_team_name=rider.name,
            commence_time=NOW - timedelta(days=2),
            status="completed",
        )
        session.add(rider_small)

        # AHL team recent game (small)
        ahl_g = Event(
            sport_id=sports["ahl"].id,
            home_team_id=ahl_team.id,
            home_team_name=ahl_team.name,
            away_team_name="Rochester Americans",
            commence_time=NOW - timedelta(days=3),
            status="completed",
        )
        session.add(ahl_g)
        session.commit()

        rows = await compute_team_size_scores_30d(db, now=NOW)
        by_name = {r["team_name"]: r for r in rows}
        assert by_name["UConn Huskies"]["game_count"] == 3
        assert by_name["UConn Huskies"]["size_score"] == sorted(recent_scores)[1]
        assert by_name["Rider Broncs"]["game_count"] == 4
        assert (
            by_name["UConn Huskies"]["size_score"]
            > by_name["Rider Broncs"]["size_score"]
            > by_name["Toronto Marlies"]["size_score"]
        )

        report = await build_size_report(db, now=NOW, limit=20)
        assert report["team_count"] >= 3
        assert report["biggest_teams"][0]["team_name"] == "UConn Huskies"
        assert report["smallest_teams"][0]["team_name"] in {
            "Toronto Marlies",
            "Rochester Americans",
        }
        assert report["smallest_teams"][0]["size_score"] == 10.0

    def test_admin_size_report_endpoint_auth_and_payload(self, monkeypatch):
        monkeypatch.setenv("ADMIN_SECRET", "test-size-secret")
        session, sports = _new_sqlite_session()
        ev = Event(
            sport_id=sports["nba"].id,
            home_team_name="Boston Celtics",
            away_team_name="Dallas Mavericks",
            commence_time=datetime.now(timezone.utc) + timedelta(hours=2),
            status="scheduled",
        )
        session.add(ev)
        session.commit()

        async def _override_db():
            yield _AsyncShim(session)

        app.dependency_overrides[get_db] = _override_db
        try:
            client = TestClient(app)
            unauth = client.get("/api/admin/ranking/size-report")
            assert unauth.status_code == 403

            ok = client.get(
                "/api/admin/ranking/size-report?limit=5",
                headers={"Authorization": "Bearer test-size-secret"},
            )
            assert ok.status_code == 200
            body = ok.json()
            assert set(body.keys()) >= {
                "as_of",
                "game_count",
                "team_count",
                "biggest_games",
                "smallest_games",
                "biggest_teams",
                "smallest_teams",
            }
            assert any(g["event_id"] == ev.id for g in body["biggest_games"])
        finally:
            app.dependency_overrides.pop(get_db, None)
            monkeypatch.delenv("ADMIN_SECRET", raising=False)
            assert hasattr(admin_ranking_eval, "get_ranking_size_report")


class TestFableReviewBlockers11937:
    """Guard all four fixes requested by Fable on PR #14031."""

    def test_missing_signal_or_one_short_book_never_drops_major_league_band(self):
        # Fable blocker #4 table:
        nba_21 = how_big_is_this(
            GameSizeSignals(
                sport_key="basketball_nba",
                pregame_bookmaker_count=21,
                has_kalshi=True,
                has_polymarket=True,
                has_espn=False,
            ),
            kind="game",
        )
        nba_20 = how_big_is_this(
            GameSizeSignals(
                sport_key="basketball_nba",
                pregame_bookmaker_count=20,
                has_kalshi=True,
                has_polymarket=True,
                has_espn=False,
            ),
            kind="game",
        )
        nhl_22_one_venue = how_big_is_this(
            GameSizeSignals(
                sport_key="icehockey_nhl",
                pregame_bookmaker_count=22,
                has_kalshi=True,
                has_polymarket=False,
                has_espn=False,
            ),
            kind="game",
        )
        nhl_21_one_venue = how_big_is_this(
            GameSizeSignals(
                sport_key="icehockey_nhl",
                pregame_bookmaker_count=21,
                has_kalshi=True,
                has_polymarket=False,
                has_espn=False,
            ),
            kind="game",
        )
        nhl_20_no_venue = how_big_is_this(
            GameSizeSignals(
                sport_key="icehockey_nhl",
                pregame_bookmaker_count=20,
                has_kalshi=False,
                has_polymarket=False,
                has_espn=False,
            ),
            kind="game",
        )
        nfl_23_one_venue_no_espn = how_big_is_this(
            GameSizeSignals(
                sport_key="americanfootball_nfl",
                pregame_bookmaker_count=23,
                has_kalshi=True,
                has_polymarket=False,
                has_espn=False,
            ),
            kind="game",
        )
        p4_college_full = how_big_is_this(
            GameSizeSignals(
                sport_key="basketball_ncaab",
                pregame_bookmaker_count=22,
                has_kalshi=True,
                has_polymarket=True,
                has_espn=True,
                home_team="Duke Blue Devils",
                away_team="North Carolina Tar Heels",
            ),
            kind="game",
        )

        assert size_band_from_score(nba_21) == 5
        assert size_band_from_score(nba_20) == 5
        assert nba_21 > nba_20
        assert size_band_from_score(nfl_23_one_venue_no_espn) == 5
        assert size_band_from_score(nhl_22_one_venue) == 4
        assert size_band_from_score(nhl_21_one_venue) == 4
        assert size_band_from_score(nhl_20_no_venue) == 4
        assert nhl_22_one_venue > nhl_21_one_venue > nhl_20_no_venue
        assert size_band_from_score(p4_college_full) == 3
        assert nhl_20_no_venue > p4_college_full

    def test_skipped_lookup_real_card_with_wps_falls_back_to_league_baseline(self):
        # Fable blocker #3: real feed cards carry win_probability_sources without
        # pregame_bookmaker_count when the stored lookup fails or is skipped.
        from app.utils.size_score import game_size_signals_from_feed_item
        from app.utils.sports_all_order import _live_game_size_band, order_sports_all_feed

        nhl_real_card_no_lookup = {
            "id": 901,
            "sport": "icehockey_nhl",
            "status": "live",
            "home_team": "Boston Bruins",
            "away_team": "Toronto Maple Leafs",
            "win_probability_sources": {"betting": 0.52},
            "current_odds": {"home_probability": 0.52, "away_probability": 0.48},
            "commence_time": NOW.isoformat(),
        }
        p4_real_card_no_lookup = {
            "id": 902,
            "sport": "basketball_ncaab",
            "status": "live",
            "home_team": "Duke Blue Devils",
            "away_team": "Wake Forest Demon Deacons",
            "win_probability_sources": {"betting": 0.51, "espn": 0.52, "kalshi": 0.51},
            "espn_win_prob_home": 0.52,
            "current_odds": {"home_probability": 0.51, "away_probability": 0.49},
            "commence_time": NOW.isoformat(),
        }

        _sig, has_stored = game_size_signals_from_feed_item(nhl_real_card_no_lookup)
        assert has_stored is False
        assert _live_game_size_band(nhl_real_card_no_lookup) == 4
        assert _live_game_size_band(p4_real_card_no_lookup) == 3

        ordered = order_sports_all_feed(
            [
                {"type": "event", "data": p4_real_card_no_lookup, "score": 90.0},
                {"type": "event", "data": nhl_real_card_no_lookup, "score": 10.0},
            ],
            now=NOW,
            game_size_scores=None,
        )
        assert [c["data"]["id"] for c in ordered] == [901, 902]

    async def test_load_live_sports_size_scores_logs_warning_and_rolls_back_savepoint(self, caplog):
        import logging
        from app.routes.feed import _load_live_sports_size_scores

        class _Savepoint:
            def __init__(self):
                self.rolled_back = False

            async def rollback(self):
                self.rolled_back = True

        sp = _Savepoint()

        class _FailingDB:
            async def begin_nested(self):
                return sp

            async def execute(self, *_a, **_k):
                raise RuntimeError("boom statement failure")

        caplog.set_level(logging.WARNING)
        out = await _load_live_sports_size_scores(
            _FailingDB(),
            [{"type": "event", "data": {"id": 42, "status": "live"}}],
        )
        assert out == {}
        assert sp.rolled_back is True
        assert any(
            "sports_live_size_lookup" in r.message and "path=fallback" in r.message and "elapsed_ms=" in r.message
            for r in caplog.records
        )

    def test_signalless_major_league_band_floors_hold_exact_481a_bands(self):
        nfl = how_big_is_this(
            GameSizeSignals(
                sport_key="americanfootball_nfl",
                pregame_bookmaker_count=0,
                has_kalshi=False,
                has_polymarket=False,
                has_espn=False,
            ),
            kind="game",
        )
        nba = how_big_is_this(
            GameSizeSignals(
                sport_key="basketball_nba",
                pregame_bookmaker_count=0,
                has_kalshi=False,
                has_polymarket=False,
                has_espn=False,
            ),
            kind="game",
        )
        assert size_band_from_score(nfl) == 5, f"signal-less NFL dropped below Band 5: {nfl}"
        assert size_band_from_score(nba) == 5, f"signal-less NBA dropped below Band 5: {nba}"

        for sk in ("icehockey_nhl", "baseball_mlb", "soccer_epl"):
            s = how_big_is_this(
                GameSizeSignals(
                    sport_key=sk,
                    pregame_bookmaker_count=0,
                    has_kalshi=False,
                    has_polymarket=False,
                    has_espn=False,
                ),
                kind="game",
            )
            assert size_band_from_score(s) == 4, f"signal-less {sk} dropped below Band 4: {s}"

    async def test_live_sports_size_lookup_defaults_to_250ms_and_route_uses_default(self):
        import ast
        import inspect
        import textwrap
        from types import SimpleNamespace
        import app.routes.feed as feed_mod

        assert feed_mod.LIVE_SPORTS_SIZE_LOOKUP_TIMEOUT_MS == 250
        sig = inspect.signature(feed_mod._load_live_sports_size_scores)
        assert sig.parameters["timeout_ms"].default == 250

        tree = ast.parse(textwrap.dedent(inspect.getsource(feed_mod.get_feed)))
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_load_live_sports_size_scores"
        ]
        assert len(calls) >= 1
        for call in calls:
            assert len(call.args) == 2
            assert all(kw.arg != "timeout_ms" for kw in call.keywords)

        executed: list[tuple[str, object]] = []

        class _Savepoint:
            async def rollback(self):
                pass

        class _CaptureTimeoutDB:
            bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

            async def begin_nested(self):
                return _Savepoint()

            async def execute(self, stmt, params=None, *_a, **_k):
                sql = str(stmt)
                executed.append((sql, params))
                if "statement_timeout" in sql:
                    return None
                raise RuntimeError("stop after capturing timeout")

        await feed_mod._load_live_sports_size_scores(
            _CaptureTimeoutDB(),
            [{"type": "event", "data": {"id": 999, "status": "live"}}],
        )
        assert any(
            "statement_timeout" in sql and params == {"ms": "250ms"}
            for sql, params in executed
        )

    async def test_load_pregame_bookmaker_counts_accepts_prebound_commence_times(self):
        session, sports = _new_sqlite_session()
        db = _AsyncShim(session)

        kickoff = datetime(2027, 4, 10, 18, 0, tzinfo=timezone.utc)
        ev = Event(
            sport_id=sports["ncaab"].id,
            home_team_name="Fordham Rams",
            away_team_name="Hofstra Pride",
            commence_time=kickoff,
            status="live",
        )
        session.add(ev)
        session.flush()
        for idx in range(6):
            session.add(
                OddsSnapshot(
                    event_id=ev.id,
                    bookmaker=f"bk_{idx:02d}",
                    captured_at=kickoff - timedelta(minutes=30),
                    home_win_probability=0.55,
                    away_win_probability=0.45,
                )
            )
        session.add(
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="live_only",
                captured_at=kickoff + timedelta(minutes=15),
                home_win_probability=0.80,
                away_win_probability=0.20,
            )
        )
        session.commit()

        from_db = await load_pregame_bookmaker_counts(db, [ev.id])
        from_bound = await load_pregame_bookmaker_counts(
            db, [ev.id], commence_by_id={ev.id: kickoff}
        )
        assert from_db[ev.id] == 6
        assert from_bound[ev.id] == 6

    async def test_live_sports_redis_cache_skips_prestart_hits_started_and_fails_open(
        self, monkeypatch, caplog
    ):
        import logging
        import app.routes.feed as feed_mod
        from app.utils import request_cache as _rc
        from app.utils import size_score as _ss

        session, sports = _new_sqlite_session()
        db = _AsyncShim(session)
        now_utc = datetime.now(timezone.utc)

        started_ev = Event(
            sport_id=sports["ncaab"].id,
            home_team_name="Fordham Rams",
            away_team_name="Hofstra Pride",
            commence_time=now_utc - timedelta(hours=1),
            status="live",
            win_probability_sources={"betting": 0.55, "espn": 0.56},
            espn_win_prob_home=0.56,
        )
        prestart_ev = Event(
            sport_id=sports["nba"].id,
            home_team_name="Boston Celtics",
            away_team_name="Miami Heat",
            commence_time=now_utc + timedelta(hours=1),
            status="live",
            win_probability_sources={"betting": 0.65},
        )
        session.add_all([started_ev, prestart_ev])
        session.flush()
        for idx in range(5):
            session.add(
                OddsSnapshot(
                    event_id=started_ev.id,
                    bookmaker=f"bk_{idx}",
                    captured_at=started_ev.commence_time - timedelta(minutes=10),
                    home_win_probability=0.55,
                    away_win_probability=0.45,
                )
            )
        session.commit()

        store: dict[str, str] = {}

        class _FakePipeline:
            def __init__(self):
                self._ops: list[tuple[str, str, int | None]] = []

            def set(self, key, val, ex=None):
                self._ops.append((key, val, ex))

            async def execute(self):
                for key, val, _ex in self._ops:
                    store[key] = val
                return [True] * len(self._ops)

        class _FakeRedis:
            async def mget(self, keys):
                return [store.get(k) for k in keys]

            def pipeline(self, transaction=False):
                return _FakePipeline()

        fake_redis = _FakeRedis()

        async def _get_redis():
            return fake_redis

        monkeypatch.setattr(_rc, "get_shared_async_redis", _get_redis)

        started_key = feed_mod._live_pregame_cache_key(
            started_ev.id, started_ev.commence_time
        )
        prestart_key = feed_mod._live_pregame_cache_key(
            prestart_ev.id, prestart_ev.commence_time
        )
        assert started_key is not None and prestart_key is not None

        feed_items = [
            {
                "type": "event",
                "data": {
                    "id": started_ev.id,
                    "status": "live",
                    "commence_time": started_ev.commence_time.isoformat(),
                },
            },
            {
                "type": "event",
                "data": {
                    "id": prestart_ev.id,
                    "status": "live",
                    "commence_time": prestart_ev.commence_time.isoformat(),
                },
            },
        ]

        caplog.set_level(logging.INFO)
        first = await feed_mod._load_live_sports_size_scores(db, feed_items)
        assert started_ev.id in first and prestart_ev.id in first
        assert started_key in store
        assert store[started_key] == "5"
        assert prestart_key not in store

        # Second call: started_ev hits cache; ONLY prestart_ev should query DB pregame counts.
        queried_ids: list[list[int]] = []
        orig_load = _ss.load_pregame_bookmaker_counts

        async def _spy_load(spy_db, event_ids, **kwargs):
            queried_ids.append(list(event_ids))
            return await orig_load(spy_db, event_ids, **kwargs)

        monkeypatch.setattr(_ss, "load_pregame_bookmaker_counts", _spy_load)
        second = await feed_mod._load_live_sports_size_scores(db, feed_items)
        assert second == first
        assert queried_ids == [[prestart_ev.id]]
        assert any(
            "cache_hits=1" in r.message and "cache_misses=1" in r.message
            for r in caplog.records
        )

        # Third call when ONLY started_ev is live: 0 snapshot queries total.
        queried_ids.clear()
        third = await feed_mod._load_live_sports_size_scores(db, [feed_items[0]])
        assert third[started_ev.id] == first[started_ev.id]
        assert queried_ids == []

        # Degraded Redis still fails open cleanly.
        class _BrokenRedis:
            async def mget(self, _keys):
                raise RuntimeError("redis down")

        async def _get_broken_redis():
            return _BrokenRedis()

        monkeypatch.setattr(_rc, "get_shared_async_redis", _get_broken_redis)
        fourth = await feed_mod._load_live_sports_size_scores(db, [feed_items[0]])
        assert fourth[started_ev.id] == first[started_ev.id]

    async def test_load_pregame_bookmaker_counts_sqlite_counts_exact_start_and_excludes_post_start(
        self,
    ):
        session, sports = _new_sqlite_session()
        db = _AsyncShim(session)

        kickoff = datetime(2027, 4, 10, 18, 0, tzinfo=timezone.utc)
        ev = Event(
            sport_id=sports["ncaab"].id,
            home_team_name="Fordham Rams",
            away_team_name="Hofstra Pride",
            commence_time=kickoff,
            status="live",
        )
        session.add(ev)
        session.flush()
        session.add_all(
            [
                OddsSnapshot(
                    event_id=ev.id,
                    bookmaker="pre_bk",
                    captured_at=kickoff - timedelta(minutes=1),
                    home_win_probability=0.55,
                    away_win_probability=0.45,
                ),
                OddsSnapshot(
                    event_id=ev.id,
                    bookmaker="exact_start_bk",
                    captured_at=kickoff,
                    home_win_probability=0.55,
                    away_win_probability=0.45,
                ),
                OddsSnapshot(
                    event_id=ev.id,
                    bookmaker="post_start_bk",
                    captured_at=kickoff + timedelta(seconds=1),
                    home_win_probability=0.55,
                    away_win_probability=0.45,
                ),
            ]
        )
        session.commit()

        counts = await load_pregame_bookmaker_counts(db, [ev.id])
        assert counts == {ev.id: 2}

    async def test_live_sports_cache_guards_prestart_read_ttl_negative_zero_and_start_move(
        self, monkeypatch
    ):
        import app.routes.feed as feed_mod
        from app.utils import request_cache as _rc
        from app.utils import size_score as _ss

        session, sports = _new_sqlite_session()
        db = _AsyncShim(session)
        now_utc = datetime(2027, 4, 10, 19, 0, tzinfo=timezone.utc)

        class _FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now_utc if tz is not None else now_utc.replace(tzinfo=None)

        monkeypatch.setattr(feed_mod, "datetime", _FixedDateTime)

        started_ev = Event(
            sport_id=sports["ncaab"].id,
            home_team_name="Fordham Rams",
            away_team_name="Hofstra Pride",
            commence_time=now_utc - timedelta(hours=1),
            status="live",
            win_probability_sources={"betting": 0.55},
        )
        prestart_ev = Event(
            sport_id=sports["nba"].id,
            home_team_name="Boston Celtics",
            away_team_name="Miami Heat",
            commence_time=now_utc + timedelta(minutes=20),
            status="live",
            win_probability_sources={"betting": 0.65},
        )
        zero_books_ev = Event(
            sport_id=sports["ncaab"].id,
            home_team_name="Yale Bulldogs",
            away_team_name="Harvard Crimson",
            commence_time=now_utc - timedelta(minutes=45),
            status="live",
            win_probability_sources={"espn": 0.52},
            espn_win_prob_home=0.52,
        )
        session.add_all([started_ev, prestart_ev, zero_books_ev])
        session.flush()
        for idx in range(5):
            session.add(
                OddsSnapshot(
                    event_id=started_ev.id,
                    bookmaker=f"bk_{idx}",
                    captured_at=started_ev.commence_time - timedelta(minutes=10),
                    home_win_probability=0.55,
                    away_win_probability=0.45,
                )
            )
        session.commit()

        store: dict[str, str] = {}
        set_ttls: list[tuple[str, str, int | None]] = []

        class _FakePipeline:
            def set(self, key, val, ex=None):
                set_ttls.append((key, val, ex))
                store[key] = val

            async def execute(self):
                return [True]

        class _FakeRedis:
            async def mget(self, keys):
                return [store.get(k) for k in keys]

            def pipeline(self, transaction=False):
                return _FakePipeline()

        async def _get_redis():
            return _FakeRedis()

        monkeypatch.setattr(_rc, "get_shared_async_redis", _get_redis)

        queried_ids: list[list[int]] = []
        orig_load = _ss.load_pregame_bookmaker_counts

        async def _spy_load(spy_db, event_ids, **kwargs):
            queried_ids.append(list(event_ids))
            return await orig_load(spy_db, event_ids, **kwargs)

        monkeypatch.setattr(_ss, "load_pregame_bookmaker_counts", _spy_load)

        # 1) Pre-started game with bogus cached value must NOT use cache on READ.
        prestart_key = feed_mod._live_pregame_cache_key(
            prestart_ev.id, prestart_ev.commence_time
        )
        assert prestart_key is not None
        store[prestart_key] = "99"
        await feed_mod._load_live_sports_size_scores(
            db,
            [
                {
                    "type": "event",
                    "data": {
                        "id": prestart_ev.id,
                        "status": "live",
                        "commence_time": prestart_ev.commence_time.isoformat(),
                    },
                }
            ],
        )
        assert queried_ids == [[prestart_ev.id]]

        # 2) Negative cached count must be rejected on READ; fallback queries DB.
        started_key = feed_mod._live_pregame_cache_key(
            started_ev.id, started_ev.commence_time
        )
        assert started_key is not None
        store[started_key] = "-3"
        assert await feed_mod._read_cached_live_pregame_counts(
            {started_ev.id: int(started_ev.commence_time.timestamp())}
        ) == {}
        queried_ids.clear()
        await feed_mod._load_live_sports_size_scores(
            db,
            [
                {
                    "type": "event",
                    "data": {
                        "id": started_ev.id,
                        "status": "live",
                        "commence_time": started_ev.commence_time.isoformat(),
                    },
                },
                {
                    "type": "event",
                    "data": {
                        "id": zero_books_ev.id,
                        "status": "live",
                        "commence_time": zero_books_ev.commence_time.isoformat(),
                    },
                },
            ],
        )
        # 3) Write must pass positive TTL for >0 books and short zero TTL for 0 books (#14259).
        assert store.get(started_key) == "5"
        assert any(
            k == started_key and ex == feed_mod.LIVE_SPORTS_PREGAME_CACHE_TTL_SECONDS
            for k, _v, ex in set_ttls
        )
        zero_key = feed_mod._live_pregame_cache_key(
            zero_books_ev.id, zero_books_ev.commence_time
        )
        assert store.get(zero_key) == "0"
        assert any(
            k == zero_key and ex == feed_mod.LIVE_SPORTS_PREGAME_ZERO_CACHE_TTL_SECONDS
            for k, _v, ex in set_ttls
        )

        # 3b) Repeat call reuses both positive and 0-count cached entries without hitting DB.
        queried_ids.clear()
        await feed_mod._load_live_sports_size_scores(
            db,
            [
                {
                    "type": "event",
                    "data": {
                        "id": started_ev.id,
                        "status": "live",
                        "commence_time": started_ev.commence_time.isoformat(),
                    },
                },
                {
                    "type": "event",
                    "data": {
                        "id": zero_books_ev.id,
                        "status": "live",
                        "commence_time": zero_books_ev.commence_time.isoformat(),
                    },
                },
            ],
        )
        assert queried_ids == []

        # 4) Moving start time later misses the old key and re-queries DB.
        started_ev.commence_time = now_utc - timedelta(minutes=15)
        session.commit()
        queried_ids.clear()
        await feed_mod._load_live_sports_size_scores(
            db,
            [
                {
                    "type": "event",
                    "data": {
                        "id": started_ev.id,
                        "status": "live",
                        "commence_time": started_ev.commence_time.isoformat(),
                    },
                }
            ],
        )
        assert queried_ids == [[started_ev.id]]
        moved_key = feed_mod._live_pregame_cache_key(
            started_ev.id, started_ev.commence_time
        )
        assert moved_key != started_key
        assert store.get(moved_key) == "5"

    async def test_live_sports_size_lookup_caps_db_misses_per_request_and_drains_remaining(
        self, monkeypatch
    ):
        """#14259: Busy slates cap uncached DB probes per request and do not cache deferred IDs."""
        import app.routes.feed as feed_mod
        from app.utils import request_cache as _rc
        from app.utils import size_score as _ss

        session, sports = _new_sqlite_session()
        db = _AsyncShim(session)
        now_utc = datetime(2025, 4, 10, 19, 0, tzinfo=timezone.utc)

        class _FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now_utc if tz is not None else now_utc.replace(tzinfo=None)

        monkeypatch.setattr(feed_mod, "datetime", _FixedDateTime)

        start_time = now_utc - timedelta(minutes=30)
        ev_no_pri_1 = Event(
            sport_id=sports["ncaab"].id,
            home_team_name="Team A",
            away_team_name="Team B",
            commence_time=start_time,
            status="live",
            win_probability_sources={},
        )
        ev_no_pri_2 = Event(
            sport_id=sports["ncaab"].id,
            home_team_name="Team C",
            away_team_name="Team D",
            commence_time=start_time,
            status="live",
            win_probability_sources={},
        )
        ev_pri_1 = Event(
            sport_id=sports["nba"].id,
            home_team_name="Boston Celtics",
            away_team_name="Miami Heat",
            commence_time=start_time,
            status="live",
            win_probability_sources={"betting": 0.6},
        )
        ev_pri_2 = Event(
            sport_id=sports["ncaab"].id,
            home_team_name="Duke Blue Devils",
            away_team_name="UNC Tar Heels",
            commence_time=start_time,
            status="live",
            espn_win_prob_home=0.55,
            win_probability_sources={"espn": 0.55},
        )
        session.add_all([ev_no_pri_1, ev_no_pri_2, ev_pri_1, ev_pri_2])
        session.flush()
        for ev in (ev_no_pri_1, ev_no_pri_2, ev_pri_1, ev_pri_2):
            session.add(
                OddsSnapshot(
                    event_id=ev.id,
                    bookmaker="draftkings",
                    captured_at=start_time - timedelta(minutes=10),
                    home_win_probability=0.55,
                    away_win_probability=0.45,
                )
            )
        session.commit()

        store: dict[str, str] = {}

        class _FakePipeline:
            def set(self, key, val, ex=None):
                store[key] = val

            async def execute(self):
                return [True]

        class _FakeRedis:
            async def mget(self, keys):
                return [store.get(k) for k in keys]

            def pipeline(self, transaction=False):
                return _FakePipeline()

        async def _get_redis():
            return _FakeRedis()

        monkeypatch.setattr(_rc, "get_shared_async_redis", _get_redis)
        monkeypatch.setattr(feed_mod, "LIVE_SPORTS_PREGAME_MAX_DB_MISSES_PER_REQUEST", 2)

        queried_batches: list[list[int]] = []
        orig_load = _ss.load_pregame_bookmaker_counts

        async def _spy_load(spy_db, event_ids, **kwargs):
            queried_batches.append(sorted(event_ids))
            return await orig_load(spy_db, event_ids, **kwargs)

        monkeypatch.setattr(_ss, "load_pregame_bookmaker_counts", _spy_load)

        feed_items = [
            {
                "type": "event",
                "data": {
                    "id": ev.id,
                    "status": "live",
                    "commence_time": ev.commence_time.isoformat(),
                },
            }
            for ev in (ev_no_pri_1, ev_no_pri_2, ev_pri_1, ev_pri_2)
        ]

        # Call 1: queries only 2 prioritized misses (betting + espn), scores all 4, caches only those 2.
        scores1 = await feed_mod._load_live_sports_size_scores(db, feed_items)
        assert set(scores1.keys()) == {ev_no_pri_1.id, ev_no_pri_2.id, ev_pri_1.id, ev_pri_2.id}
        assert queried_batches == [sorted([ev_pri_1.id, ev_pri_2.id])]
        assert len(store) == 2

        # Call 2: drains the remaining 2 deferred events cleanly, now caching all 4.
        scores2 = await feed_mod._load_live_sports_size_scores(db, feed_items)
        assert set(scores2.keys()) == {ev_no_pri_1.id, ev_no_pri_2.id, ev_pri_1.id, ev_pri_2.id}
        assert queried_batches[1] == sorted([ev_no_pri_1.id, ev_no_pri_2.id])
        assert len(store) == 4

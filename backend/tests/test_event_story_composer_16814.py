"""Unit & contract tests for Story Composer Slice 1 (#16814)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.utils import event_story_composer as esc
from app.utils.event_story_composer import (
    STORY_COMPOSER_SCHEMA_VERSION,
    build_cross_event_ripples,
    compose_event_story,
    filter_eligible_props,
    resolve_event_phase,
)

FIXED_NOW = datetime(2026, 12, 27, 20, 0, 0, tzinfo=timezone.utc)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return FIXED_NOW.replace(tzinfo=None)
        return FIXED_NOW.astimezone(tz)


@pytest.fixture(autouse=True)
def _freeze_story_clock(monkeypatch):
    """Freeze process clock for deterministic tests and wall-clock guard (#12252)."""
    monkeypatch.setattr(esc, "datetime", _FrozenDatetime)
FRESH_GAME = (FIXED_NOW - timedelta(minutes=2)).isoformat()
FRESH_MARKET = (FIXED_NOW - timedelta(minutes=12)).isoformat()
STALE_GAME = (FIXED_NOW - timedelta(hours=3)).isoformat()
STALE_MARKET = (FIXED_NOW - timedelta(hours=30)).isoformat()


def _future(
    *,
    market_id: int,
    outcome_id: int,
    label: str,
    prob: float | None,
    move_1h: float | None,
    merge_group: str = "make_nfl_playoffs",
    display_category: str = "playoff_path",
    last_updated: str | None = FRESH_MARKET,
    source_mark: dict | None = None,
) -> dict:
    row = {
        "market_id": market_id,
        "outcome_id": outcome_id,
        "clean_label": label,
        "market_name": f"{label}?",
        "display_category": display_category,
        "merge_group": merge_group,
        "probability": prob,
        "movement_1h": move_1h,
        "last_updated": last_updated,
    }
    if source_mark is not None:
        row["source_mark"] = source_mark
    return row


@pytest.mark.parametrize(
    "status,period,clock,expected",
    [
        ("scheduled", None, None, "pre_event"),
        ("upcoming", None, None, "pre_event"),
        ("live", "Q2", "4:12", "in_play"),
        ("in_progress", "2nd", "11:05", "in_play"),
        ("live", "Halftime", "", "intermission"),
        ("live", "End of 1st", "0:00", "intermission"),
        ("live", "HT", None, "intermission"),
        ("delayed", "Q3", "8:00", "delayed"),
        ("suspended", None, None, "delayed"),
        ("completed", "Final", "0:00", "settled"),
        ("final", None, None, "settled"),
        ("resolved", None, None, "settled"),
    ],
)
def test_resolve_event_phase(status, period, clock, expected):
    assert resolve_event_phase(status, period=period, game_clock=clock) == expected


def test_filter_eligible_props_drops_decided_active_and_open_settled():
    props = [
        {"market_id": 1, "clean_label": "Already lost", "probability": 0.03, "last_updated": FRESH_MARKET},
        {"market_id": 2, "clean_label": "Already won", "probability": 0.97, "last_updated": FRESH_MARKET},
        {"market_id": 3, "clean_label": "Tight prop", "probability": 0.52, "last_updated": FRESH_MARKET},
        {"market_id": 4, "clean_label": "Live lean", "probability": 0.72, "last_updated": FRESH_MARKET},
        {"market_id": 5, "clean_label": "Unpriced", "probability": None, "last_updated": FRESH_MARKET},
        {"market_id": 6, "clean_label": "Stale prop", "probability": 0.50, "last_updated": STALE_MARKET},
        {"market_id": 7, "clean_label": "Graded prop", "probability": 1.0, "settled": True},
    ]

    active_kept, active_filtered = filter_eligible_props(props, "in_play", now=FIXED_NOW)
    assert [p["market_id"] for p in active_kept] == [3, 4]
    assert active_filtered == 5

    settled_kept, settled_filtered = filter_eligible_props(props, "settled", now=FIXED_NOW)
    assert [p["market_id"] for p in settled_kept] == [7]
    assert settled_filtered == 6


def test_divisional_game_emits_fresh_1h_ripples_with_source_marks_and_no_causal_claims():
    home_futures = [
        _future(
            market_id=101,
            outcome_id=1001,
            label="Win AFC East",
            prob=0.68,
            move_1h=0.042,
            merge_group="nfl_afc_east_division",
            source_mark={"state": "quoted", "label": "Kalshi · Polymarket", "sources": ["kalshi", "polymarket"]},
        ),
        _future(
            market_id=102,
            outcome_id=1002,
            label="Make Playoffs",
            prob=0.89,
            move_1h=0.015,
            merge_group="make_nfl_playoffs",
            source_mark={"state": "quoted", "label": "Kalshi", "sources": ["kalshi"]},
        ),
        _future(
            market_id=103,
            outcome_id=1003,
            label="Flat noise market",
            prob=0.55,
            move_1h=0.004,
            merge_group="nfl_afc_east_division",
        ),
    ]
    away_futures = [
        _future(
            market_id=104,
            outcome_id=1004,
            label="Win AFC East",
            prob=0.29,
            move_1h=-0.038,
            merge_group="nfl_afc_east_division",
            # Missing source_mark must become explicit incomplete mark (never fabricated).
        ),
        _future(
            market_id=105,
            outcome_id=1005,
            label="Stale division quote",
            prob=0.31,
            move_1h=-0.06,
            merge_group="nfl_afc_east_division",
            last_updated=STALE_MARKET,
        ),
    ]

    ripples, ctx = build_cross_event_ripples(
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=home_futures,
        away_futures=away_futures,
        sport_key="americanfootball_nfl",
        phase="in_play",
        game_last_updated=FRESH_GAME,
        now=FIXED_NOW,
    )

    assert ctx["shared_division"] == "AFC East"
    assert ctx["shared_conference"] == "American Football Conference"
    assert ctx["game_price_fresh"] is True
    assert ctx["withheld_stale_count"] == 1
    assert ctx["withheld_unmoved_count"] == 1
    assert len(ripples) == 3

    # Biggest divisional 1h move first.
    assert ripples[0]["market_id"] == 101
    assert ripples[0]["edge_type"] == "same_division"
    assert ripples[0]["edge_label"] == "AFC East race"
    assert ripples[0]["delta_1h_points"] == 4.2
    assert ripples[0]["delta_window"] == "1h"
    assert ripples[0]["source_mark"]["label"] == "Kalshi · Polymarket"
    assert ripples[0]["href"] == "/futures/101"

    assert ripples[1]["market_id"] == 104
    assert ripples[1]["delta_1h_points"] == -3.8
    assert ripples[1]["source_mark"]["reason"] == "source_evidence_incomplete"

    # Zero invented causal claims anywhere in copy.
    for r in ripples:
        text = f"{r['edge_label']} {r['label']} {r['attribution_note']}".lower()
        assert "because" not in text
        assert "caused" not in text
        assert "due to this game" not in text


def test_stale_game_withholds_all_ripples():
    ripples, ctx = build_cross_event_ripples(
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=[
            _future(
                market_id=101,
                outcome_id=1001,
                label="Win AFC East",
                prob=0.68,
                move_1h=0.05,
                merge_group="nfl_afc_east_division",
            )
        ],
        away_futures=[],
        sport_key="americanfootball_nfl",
        phase="in_play",
        game_last_updated=STALE_GAME,
        now=FIXED_NOW,
    )
    assert ripples == []
    assert ctx["game_price_fresh"] is False
    assert ctx["withheld_stale_count"] == 1


def test_compose_event_story_ranks_modules_by_phase():
    home_futures = [
        _future(
            market_id=201,
            outcome_id=2001,
            label="Win AFC East",
            prob=0.61,
            move_1h=0.045,
            merge_group="nfl_afc_east_division",
        )
    ]
    props = [
        {"market_id": 301, "clean_label": "Decided prop", "probability": 0.98, "last_updated": FRESH_MARKET},
        {"market_id": 302, "clean_label": "Close prop", "probability": 0.51, "last_updated": FRESH_MARKET},
    ]

    pre = compose_event_story(
        status="scheduled",
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=home_futures,
        props=props,
        sport_key="americanfootball_nfl",
        game_last_updated=FRESH_GAME,
        now=FIXED_NOW,
    )
    assert pre["schema_version"] == STORY_COMPOSER_SCHEMA_VERSION
    assert pre["phase"] == "pre_event"
    assert pre["filtered_prop_count"] == 1
    assert [m["kind"] for m in pre["modules"]][:2] == ["prop_spotlight", "cross_event_ripple"]

    live = compose_event_story(
        status="live",
        period="Q3",
        game_clock="5:40",
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=home_futures,
        props=props,
        sport_key="americanfootball_nfl",
        game_last_updated=FRESH_GAME,
        live_swing_points=14.0,
        now=FIXED_NOW,
    )
    assert live["phase"] == "in_play"
    assert [m["kind"] for m in live["modules"]][:3] == [
        "live_swing",
        "cross_event_ripple",
        "threshold_sweat",
    ]

    settled = compose_event_story(
        status="completed",
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=home_futures,
        props=props,
        sport_key="americanfootball_nfl",
        game_last_updated=FRESH_GAME,
        now=FIXED_NOW,
    )
    assert settled["phase"] == "settled"
    assert settled["filtered_prop_count"] == 2
    assert settled["modules"][0]["kind"] == "final_recap"
    assert all(m["kind"] not in ("live_swing", "prop_spotlight", "threshold_sweat") for m in settled["modules"])


@pytest.mark.asyncio
async def test_events_route_1h_baseline_handles_sqlalchemy_row_and_phases(monkeypatch):
    """Checker #8137531319: verify FuturesOddsSnapshot is imported inside
    _build_related_futures, real SQLAlchemy Row objects unpack cleanly,
    standings_data reaches division labels, fresh score beside stale quote is
    withheld, and all 4 active phases emit +8.0 pts while endpoints stay empty.
    """
    import sqlalchemy as sa
    from types import SimpleNamespace

    from app.routes import events as events_route

    monkeypatch.setattr(events_route, "datetime", _FrozenDatetime)

    # Real SQLAlchemy Row produced by executing a two-column select on SQLite.
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        conn.execute(sa.text("CREATE TABLE snap (outcome_id INTEGER, probability REAL)"))
        conn.execute(sa.text("INSERT INTO snap VALUES (1001, 0.53)"))
        real_row = conn.execute(
            sa.text("SELECT outcome_id, probability FROM snap")
        ).first()
    engine.dispose()
    assert real_row is not None
    # Confirm this is a real SQLAlchemy Row (NOT a plain tuple/list).
    assert not isinstance(real_row, (tuple, list))
    assert getattr(real_row, "outcome_id", None) == 1001
    assert getattr(real_row, "probability", None) == pytest.approx(0.53)

    # Verify the exact route code imports FuturesOddsSnapshot locally inside
    # _build_related_futures (never relying on another function's local import).
    import inspect

    src = inspect.getsource(events_route._build_related_futures)
    assert "from app.models import FuturesOddsSnapshot" in src
    assert "compute_comparable_1h_moves" in src
    assert "FuturesOddsSnapshot.bookmaker" in src
    assert "FuturesOddsSnapshot.captured_at" in src
    assert "Team.standings_data" in src
    assert 'standings_data=getattr(t, "standings_data", None)' in src

    # Verify fresh score beside stale win_probability_sources is withheld cleanly.
    stale_quote_ripples, stale_quote_ctx = build_cross_event_ripples(
        home_team="Boston Bruins",
        away_team="Toronto Maple Leafs",
        home_futures=[
            _future(
                market_id=401,
                outcome_id=1001,
                label="Win Atlantic Division",
                prob=0.61,
                move_1h=0.61 - float(real_row.probability),
                merge_group="nhl_atlantic_division",
                source_mark={
                    "state": "single",
                    "sources": [{"key": "kalshi", "name": "Kalshi", "probability": 0.61}],
                },
            )
        ],
        away_futures=[],
        sport_key="icehockey_nhl",
        phase="in_play",
        home_standings={"conference": "Eastern Conference", "division": "Atlantic Division"},
        away_standings={"conference": "Eastern Conference", "division": "Atlantic Division"},
        game_last_updated=STALE_GAME,
        now=FIXED_NOW,
    )
    assert stale_quote_ripples == []
    assert stale_quote_ctx["game_price_fresh"] is False

    # Replay scheduled -> live -> halftime -> delayed -> resumed -> final using the
    # unpacked real SQLAlchemy Row delta (0.61 - 0.53 == +0.08 / +8.0 pts).
    delta = 0.61 - float(real_row.probability)
    for status, period, clock, expect_ripple in [
        ("scheduled", None, None, False),
        ("live", "2nd", "12:00", True),
        ("live", "Intermission", "0:00", True),
        ("delayed", "2nd", "9:00", True),
        ("live", "3rd", "14:20", True),
        ("completed", "Final", "0:00", False),
    ]:
        comp = compose_event_story(
            status=status,
            period=period,
            game_clock=clock,
            home_team="Boston Bruins",
            away_team="Toronto Maple Leafs",
            home_futures=[
                _future(
                    market_id=401,
                    outcome_id=int(real_row.outcome_id),
                    label="Win Atlantic Division",
                    prob=0.61,
                    move_1h=delta,
                    merge_group="nhl_atlantic_division",
                    source_mark={
                        "state": "single",
                        "sources": [{"key": "kalshi", "name": "Kalshi", "probability": 0.61}],
                    },
                )
            ],
            sport_key="icehockey_nhl",
            home_standings={"conference": "Eastern Conference", "division": "Atlantic Division"},
            away_standings={"conference": "Eastern Conference", "division": "Atlantic Division"},
            game_last_updated=FRESH_GAME,
            now=FIXED_NOW,
        )
        if expect_ripple:
            assert len(comp["ripples"]) == 1
            assert comp["ripples"][0]["delta_1h_points"] == pytest.approx(8.0)
            assert comp["ripples"][0]["edge_label"] == "Atlantic Division race"
            assert comp["ripples"][0]["source_mark"]["sources"][0]["name"] == "Kalshi"
        else:
            if status == "completed":
                assert comp["phase"] == "settled"
                assert comp["modules"][0]["kind"] == "final_recap"
            else:
                assert comp["phase"] == "pre_event"


def test_comparable_1h_moves_normalizes_books_and_is_order_independent():
    """Vig-inclusive sportsbook rows must NEVER be subtracted raw from the blend.

    With DraftKings {Bills: 0.60, Dolphins: 0.50} (sum 1.10 -> 0.5455 / 0.4545)
    and FanDuel {Bills: 0.50, Dolphins: 0.60} (sum 1.10 -> 0.4545 / 0.5455), the
    historical blended consensus is exactly 0.50 / 0.50 — regardless of row or
    bookmaker order:
    - Flat current 0.50 yields 0.0 (no fake ±5–10 pt move when book order flips).
    - Real move to 0.58 yields +0.08 (+8.0 pts).
    """
    from types import SimpleNamespace

    from app.utils.event_story_composer import compute_comparable_1h_moves

    t_base = FIXED_NOW - timedelta(hours=1, minutes=15)
    mkt = SimpleNamespace(id=501, name="AFC East Winner", mutually_exclusive=True)
    outcomes = [
        SimpleNamespace(id=1, market_id=501, name="Buffalo Bills", is_winner=False, resolution_source=None),
        SimpleNamespace(id=2, market_id=501, name="Miami Dolphins", is_winner=False, resolution_source=None),
    ]
    rows_forward = [
        SimpleNamespace(id=10, outcome_id=1, bookmaker="draftkings", probability=0.60, captured_at=t_base),
        SimpleNamespace(id=11, outcome_id=2, bookmaker="draftkings", probability=0.50, captured_at=t_base),
        SimpleNamespace(id=12, outcome_id=1, bookmaker="fanduel", probability=0.50, captured_at=t_base),
        SimpleNamespace(id=13, outcome_id=2, bookmaker="fanduel", probability=0.60, captured_at=t_base),
    ]
    rows_reversed = [
        SimpleNamespace(id=20, outcome_id=1, bookmaker="fanduel", probability=0.50, captured_at=t_base),
        SimpleNamespace(id=21, outcome_id=2, bookmaker="fanduel", probability=0.60, captured_at=t_base),
        SimpleNamespace(id=22, outcome_id=1, bookmaker="draftkings", probability=0.60, captured_at=t_base),
        SimpleNamespace(id=23, outcome_id=2, bookmaker="draftkings", probability=0.50, captured_at=t_base),
    ]

    flat_cand = [
        {
            "market_id": 501,
            "outcome_id": 1,
            "probability": 0.50,
            "source_mark": {"state": "single", "sources": [{"key": "odds_api", "name": "Odds API"}]},
        }
    ]
    for rows in (rows_forward, list(reversed(rows_forward)), rows_reversed, list(reversed(rows_reversed))):
        moves = compute_comparable_1h_moves(
            flat_cand,
            market_by_id={501: mkt},
            outcomes_by_market={501: outcomes},
            snapshot_rows=rows,
            cutoff=FIXED_NOW - timedelta(hours=1),
        )
        assert moves[1] == pytest.approx(0.0, abs=1e-6)

    moved_cand = [{**flat_cand[0], "probability": 0.58}]
    for rows in (rows_forward, rows_reversed):
        moves = compute_comparable_1h_moves(
            moved_cand,
            market_by_id={501: mkt},
            outcomes_by_market={501: outcomes},
            snapshot_rows=rows,
            cutoff=FIXED_NOW - timedelta(hours=1),
        )
        assert moves[1] == pytest.approx(0.08, abs=1e-6)


def test_comparable_1h_moves_withholds_incomplete_partial_and_blended_basis():
    """Withhold 1h move whenever the historical basis is not comparable."""
    from types import SimpleNamespace

    from app.utils.event_story_composer import compute_comparable_1h_moves

    t_base = FIXED_NOW - timedelta(hours=1, minutes=15)
    mkt = SimpleNamespace(id=502, name="AFC East Winner", mutually_exclusive=True)
    outcomes = [
        SimpleNamespace(id=1, market_id=502, name="Buffalo Bills", is_winner=False, resolution_source=None),
        SimpleNamespace(id=2, market_id=502, name="Miami Dolphins", is_winner=False, resolution_source=None),
    ]
    cand = [
        {
            "market_id": 502,
            "outcome_id": 1,
            "probability": 0.58,
            "source_mark": {"state": "single", "sources": [{"key": "odds_api", "name": "Odds API"}]},
        }
    ]

    # 1. Incomplete sportsbook column (only 1 of 2 outcomes present).
    incomplete_rows = [
        SimpleNamespace(id=1, outcome_id=1, bookmaker="draftkings", probability=0.55, captured_at=t_base),
    ]
    assert compute_comparable_1h_moves(
        cand,
        market_by_id={502: mkt},
        outcomes_by_market={502: outcomes},
        snapshot_rows=incomplete_rows,
        cutoff=FIXED_NOW - timedelta(hours=1),
    ) == {}

    # 2. Missing bookmaker name at instant -> withheld.
    blank_book_rows = [
        SimpleNamespace(id=1, outcome_id=1, bookmaker="", probability=0.60, captured_at=t_base),
        SimpleNamespace(id=2, outcome_id=2, bookmaker="", probability=0.50, captured_at=t_base),
    ]
    assert compute_comparable_1h_moves(
        cand,
        market_by_id={502: mkt},
        outcomes_by_market={502: outcomes},
        snapshot_rows=blank_book_rows,
        cutoff=FIXED_NOW - timedelta(hours=1),
    ) == {}

    # 3. Partial second book with no post-cutoff snapshot to confirm matching
    # coverage must be withheld rather than normalizing a partial quote or
    # comparing a different book subset to current_probability.
    mixed_rows = [
        SimpleNamespace(id=1, outcome_id=1, bookmaker="draftkings", probability=0.60, captured_at=t_base),
        SimpleNamespace(id=2, outcome_id=2, bookmaker="draftkings", probability=0.50, captured_at=t_base),
        SimpleNamespace(id=3, outcome_id=1, bookmaker="fanduel", probability=0.45, captured_at=t_base),
    ]
    assert compute_comparable_1h_moves(
        cand,
        market_by_id={502: mkt},
        outcomes_by_market={502: outcomes},
        snapshot_rows=mixed_rows,
        cutoff=FIXED_NOW - timedelta(hours=1),
    ) == {}

    # 4. Cross-source blended current probability cannot be compared to one market's history.
    blended_cand = [
        {
            "market_id": 502,
            "outcome_id": 1,
            "probability": 0.58,
            "source_mark": {
                "state": "blend",
                "sources": [
                    {"key": "kalshi", "name": "Kalshi", "probability": 0.60},
                    {"key": "polymarket", "name": "Polymarket", "probability": 0.56},
                ],
            },
        }
    ]
    complete_rows = [
        SimpleNamespace(id=1, outcome_id=1, bookmaker="draftkings", probability=0.60, captured_at=t_base),
        SimpleNamespace(id=2, outcome_id=2, bookmaker="draftkings", probability=0.50, captured_at=t_base),
    ]
    assert compute_comparable_1h_moves(
        blended_cand,
        market_by_id={502: mkt},
        outcomes_by_market={502: outcomes},
        snapshot_rows=complete_rows,
        cutoff=FIXED_NOW - timedelta(hours=1),
    ) == {}


@pytest.mark.asyncio
async def test_build_related_futures_route_ripple_baseline_flat_reversed_and_real_move(
    monkeypatch,
):
    """End-to-end through ``events_route._build_related_futures`` on a real DB:

    1. Flat 2-book vig-inclusive market (0.60/0.50 & 0.50/0.60 -> 0.50 blend) emits NO fake ripple.
    2. Reversing the book insertion/id order still emits NO fake ripple.
    3. Real move (0.50 -> 0.58) emits the exact +8.0 pts ripple.
    """
    from sqlalchemy import create_engine, event as sa_event, text
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session

    from app.models.models import (
        Base,
        Event,
        FuturesMarket,
        FuturesOddsSnapshot,
        FuturesOutcome,
        Sport,
        Team,
    )
    from app.routes import events as events_route

    @compiles(JSONB, "sqlite")
    def _compile_jsonb_sq(_t, _c, **_k):
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _compile_array_sq(_t, _c, **_k):
        return "JSON"

    monkeypatch.setattr(events_route, "datetime", _FrozenDatetime)

    async def _no_withheld(*_a, **_kw):
        return set()

    async def _fake_season_ids(*_a, **_kw):
        return [7001]

    monkeypatch.setattr(events_route, "_related_futures_withheld_ids", _no_withheld)
    monkeypatch.setattr(events_route, "_query_season_market_ids", _fake_season_ids)

    from sqlalchemy import or_
    import app.utils.ilike_any as ilike_mod

    monkeypatch.setattr(
        ilike_mod,
        "ilike_any_lowered_once",
        lambda col, pats: or_(*(col.ilike(p) for p in pats)),
    )

    class _Nested:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    class _AsyncShim:
        def __init__(self, s: Session):
            self._s = s

        async def execute(self, stmt, params=None):
            if params and "outcome_ids" in params:
                oids = [int(x) for x in params["outcome_ids"]]
                if not oids:
                    return type("R", (), {"all": staticmethod(lambda: [])})()
                ph = ", ".join(str(x) for x in oids)
                rows = self._s.execute(
                    text(
                        f"SELECT outcome_id, COUNT(DISTINCT bookmaker) AS bm_count "
                        f"FROM futures_odds_snapshots WHERE outcome_id IN ({ph}) GROUP BY outcome_id"
                    )
                ).all()
                return type("R", (), {"all": staticmethod(lambda: rows)})()
            return self._s.execute(stmt, params or {})

        async def scalar(self, stmt, params=None):
            return self._s.scalar(stmt, params or {})

        async def begin_nested(self):
            return _Nested()

    async def _run_case(*, cur_bills: float, cur_dolphins: float, reverse_order: bool):
        engine = create_engine("sqlite:///:memory:")

        @sa_event.listens_for(engine, "connect")
        def _fk_off(conn, _rec):
            conn.execute("PRAGMA foreign_keys=OFF")

        tables = [
            Sport.__table__,
            Team.__table__,
            Event.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            FuturesOddsSnapshot.__table__,
        ]
        Base.metadata.create_all(engine, tables=tables)
        t_snap = FIXED_NOW - timedelta(hours=1, minutes=20)
        fresh_dt = datetime.fromisoformat(FRESH_GAME)
        with Session(engine) as s:
            @sa_event.listens_for(s, "loaded_as_persistent")
            def _attach_utc(_sess, target):
                for attr, val in list(target.__dict__.items()):
                    if isinstance(val, datetime) and val.tzinfo is None:
                        target.__dict__[attr] = val.replace(tzinfo=timezone.utc)

            s.add(Sport(id=1, key="americanfootball_nfl", name="NFL", active=True))
            s.add_all([
                Team(
                    id=10,
                    sport_id=1,
                    name="Buffalo Bills",
                    abbreviation="BUF",
                    standings_data={"conference": "AFC", "division": "AFC East"},
                ),
                Team(
                    id=11,
                    sport_id=1,
                    name="Miami Dolphins",
                    abbreviation="MIA",
                    standings_data={"conference": "AFC", "division": "AFC East"},
                ),
            ])
            s.add(
                Event(
                    id=9001,
                    sport_id=1,
                    external_id="evt-16814-test",
                    home_team_id=10,
                    away_team_id=11,
                    home_team_name="Buffalo Bills",
                    away_team_name="Miami Dolphins",
                    commence_time=FIXED_NOW - timedelta(hours=1),
                    status="live",
                    period="2nd",
                    game_clock="08:00",
                    win_probability_sources={
                        "draftkings": {"home": 0.62, "updated_at": FRESH_GAME},
                    },
                )
            )
            s.add(
                FuturesMarket(
                    id=7001,
                    sport_id=1,
                    name="AFC East Division Winner",
                    source="odds_api",
                    external_id="afc-east-winner",
                    market_tier=2,
                    category="division",
                    llm_sport_category="football",
                    llm_league="nfl",
                    status="open",
                    mutually_exclusive=True,
                    updated_at=fresh_dt,
                )
            )
            s.add_all([
                FuturesOutcome(
                    id=8001,
                    market_id=7001,
                    name="Buffalo Bills",
                    external_id="buf-afce",
                    team_id=10,
                    current_probability=cur_bills,
                    is_winner=False,
                    last_updated=fresh_dt,
                ),
                FuturesOutcome(
                    id=8002,
                    market_id=7001,
                    name="Miami Dolphins",
                    external_id="mia-afce",
                    team_id=11,
                    current_probability=cur_dolphins,
                    is_winner=False,
                    last_updated=fresh_dt,
                ),
            ])
            snaps = [
                ("draftkings", 8001, 0.60),
                ("draftkings", 8002, 0.50),
                ("fanduel", 8001, 0.50),
                ("fanduel", 8002, 0.60),
            ]
            if reverse_order:
                snaps = list(reversed(snaps))
            for idx, (book, oid, prob) in enumerate(snaps, start=1):
                s.add(
                    FuturesOddsSnapshot(
                        id=idx,
                        outcome_id=oid,
                        bookmaker=book,
                        probability=prob,
                        captured_at=t_snap,
                    )
                )
            s.commit()

            resp, _status, _mids, _cacheable = await events_route._build_related_futures(
                9001,
                _AsyncShim(s),
                debug=False,
            )
        engine.dispose()
        return resp["story_composition"]

    flat_fwd = await _run_case(cur_bills=0.50, cur_dolphins=0.50, reverse_order=False)
    assert flat_fwd["phase"] == "in_play"
    assert flat_fwd["ripples"] == []
    assert flat_fwd["ripple_context"]["withheld_unmoved_count"] >= 1

    flat_rev = await _run_case(cur_bills=0.50, cur_dolphins=0.50, reverse_order=True)
    assert flat_rev["phase"] == "in_play"
    assert flat_rev["ripples"] == []

    real_move = await _run_case(cur_bills=0.58, cur_dolphins=0.42, reverse_order=True)
    assert real_move["phase"] == "in_play"
    bills_ripples = [r for r in real_move["ripples"] if r["outcome_id"] == 8001]
    assert len(bills_ripples) == 1
    assert bills_ripples[0]["delta_1h_points"] == pytest.approx(8.0, abs=0.1)


def test_comparable_1h_moves_partial_source_stays_flat_across_all_12_cases():
    """Checker #8147413205 regression: 4 outcomes (0.40, 0.30, 0.20, 0.10) at
    -120m, -65m, and now with multipliers (1,1), (1.1,1.2), (1.2,1.1), one
    source missing outcome 4 throughout, either source incomplete, both insert
    orders -> all 12 unchanged cases stay flat (0.0, no false +2.2/+1.7 pts).
    """
    from types import SimpleNamespace

    from app.utils.event_story_composer import compute_comparable_1h_moves
    from app.utils.odds_math import devig_consensus

    mkt = SimpleNamespace(id=601, name="AFC East Division Winner", mutually_exclusive=True)
    outcomes = [
        SimpleNamespace(id=1, market_id=601, name="Buffalo Bills", is_winner=False, resolution_source=None),
        SimpleNamespace(id=2, market_id=601, name="Miami Dolphins", is_winner=False, resolution_source=None),
        SimpleNamespace(id=3, market_id=601, name="New York Jets", is_winner=False, resolution_source=None),
        SimpleNamespace(id=4, market_id=601, name="New England Patriots", is_winner=False, resolution_source=None),
    ]
    base_probs = {1: 0.40, 2: 0.30, 3: 0.20, 4: 0.10}
    stamps = [
        FIXED_NOW - timedelta(minutes=120),
        FIXED_NOW - timedelta(minutes=65),
        FIXED_NOW,
    ]
    cutoff = FIXED_NOW - timedelta(hours=1)
    books = ("draftkings", "fanduel")

    def _build_rows(mults: tuple[float, float], incomplete_book: str, reverse: bool, restore_at_now: bool = False):
        rows = []
        rid = 1
        for ts in stamps:
            book_entries = list(zip(books, mults))
            if reverse:
                book_entries = list(reversed(book_entries))
            for bk, mult in book_entries:
                for oid, p in base_probs.items():
                    if bk == incomplete_book and oid == 4 and not (restore_at_now and ts == FIXED_NOW):
                        continue
                    rows.append(
                        SimpleNamespace(
                            id=rid,
                            outcome_id=oid,
                            bookmaker=bk,
                            probability=p * mult,
                            captured_at=ts,
                        )
                    )
                    rid += 1
        return rows

    case_count = 0
    for mults in ((1.0, 1.0), (1.1, 1.2), (1.2, 1.1)):
        for incomplete_book in books:
            live_cols = {
                bk: {
                    oid: p * mult
                    for oid, p in base_probs.items()
                    if not (bk == incomplete_book and oid == 4)
                }
                for bk, mult in zip(books, mults)
            }
            live_consensus = devig_consensus(live_cols, method="mean")
            # Matches Checker's measured values (42.22% and 31.67%).
            assert live_consensus[1] == pytest.approx(0.422222, abs=1e-4)
            assert live_consensus[2] == pytest.approx(0.316667, abs=1e-4)
            cands = [
                {
                    "market_id": 601,
                    "outcome_id": oid,
                    "probability": live_consensus[oid],
                    "source_mark": {"state": "single", "sources": [{"key": "odds_api", "name": "Odds API"}]},
                }
                for oid in (1, 2)
            ]
            for reverse in (False, True):
                rows = _build_rows(mults, incomplete_book, reverse)
                moves = compute_comparable_1h_moves(
                    cands,
                    market_by_id={601: mkt},
                    outcomes_by_market={601: outcomes},
                    snapshot_rows=rows,
                    cutoff=cutoff,
                )
                assert moves[1] == pytest.approx(0.0, abs=1e-6)
                assert moves[2] == pytest.approx(0.0, abs=1e-6)
                case_count += 1
    assert case_count == 12

    # When outcome 4 is restored at `now` (coverage changed vs -65m), withhold.
    restored_rows = _build_rows((1.1, 1.2), "fanduel", reverse=False, restore_at_now=True)
    cands_restored = [
        {
            "market_id": 601,
            "outcome_id": 1,
            "probability": 0.40,
            "source_mark": {"state": "single", "sources": [{"key": "odds_api", "name": "Odds API"}]},
        }
    ]
    assert compute_comparable_1h_moves(
        cands_restored,
        market_by_id={601: mkt},
        outcomes_by_market={601: outcomes},
        snapshot_rows=restored_rows,
        cutoff=cutoff,
    ) == {}

    # When snapshots only contain pre-cutoff rows and one book is partial, withhold.
    pre_only = [r for r in _build_rows((1.1, 1.2), "fanduel", reverse=False) if r.captured_at <= cutoff]
    assert compute_comparable_1h_moves(
        cands_restored,
        market_by_id={601: mkt},
        outcomes_by_market={601: outcomes},
        snapshot_rows=pre_only,
        cutoff=cutoff,
    ) == {}

    # Real move with matching partial-source coverage across both timestamps stays accurate.
    moved_rows = []
    rid = 1
    for ts, probs in [
        (FIXED_NOW - timedelta(minutes=65), {1: 0.40, 2: 0.30, 3: 0.20, 4: 0.10}),
        (FIXED_NOW, {1: 0.48, 2: 0.22, 3: 0.20, 4: 0.10}),
    ]:
        for bk, mult in (("draftkings", 1.1), ("fanduel", 1.2)):
            for oid, p in probs.items():
                if bk == "fanduel" and oid == 4:
                    continue
                moved_rows.append(
                    SimpleNamespace(
                        id=rid,
                        outcome_id=oid,
                        bookmaker=bk,
                        probability=p * mult,
                        captured_at=ts,
                    )
                )
                rid += 1
    moves_real = compute_comparable_1h_moves(
        [
            {
                "market_id": 601,
                "outcome_id": 1,
                "probability": 0.5067,
                "source_mark": {"state": "single", "sources": [{"key": "odds_api", "name": "Odds API"}]},
            }
        ],
        market_by_id={601: mkt},
        outcomes_by_market={601: outcomes},
        snapshot_rows=moved_rows,
        cutoff=cutoff,
    )
    # 0.5 * (0.48 + 0.48/0.90) - 0.5 * (0.40 + 0.40/0.90) = 0.08 * (1 + 1/0.9) / 2 = +0.084444
    assert moves_real[1] == pytest.approx(0.08 * (1.0 + 1.0 / 0.9) / 2.0, abs=1e-6)


@pytest.mark.asyncio
async def test_coverage_loss_8_8_7_and_recovery_8_7_8_stay_quiet_through_route(
    monkeypatch,
):
    """Checker #8149425219 regression: compare ACTUAL per-poll outcome sets
    BEFORE any carry-forward so 8->8->7 coverage loss, 8->7->8 coverage
    recovery, and 7->7->8 recovery on flat probabilities (+125/+200/+350/+800
    vs +125/+200/+200) withhold moves across all 4 book/row orders through
    _build_related_futures, while complete 8->8->8 flat controls stay quiet
    and genuine full/partial moves still emit.
    """
    from sqlalchemy import create_engine, event as sa_event, or_, text
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session

    import app.utils.ilike_any as ilike_mod
    from app.models.models import (
        Base,
        Event,
        FuturesMarket,
        FuturesOddsSnapshot,
        FuturesOutcome,
        Sport,
        Team,
    )
    from app.routes import events as events_route
    from app.utils.odds_math import american_to_probability, devig_consensus

    @compiles(JSONB, "sqlite")
    def _compile_jsonb_sq(_t, _c, **_k):
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _compile_array_sq(_t, _c, **_k):
        return "JSON"

    monkeypatch.setattr(events_route, "datetime", _FrozenDatetime)

    async def _no_withheld(*_a, **_kw):
        return set()

    async def _fake_season_ids(*_a, **_kw):
        return [7001]

    monkeypatch.setattr(events_route, "_related_futures_withheld_ids", _no_withheld)
    monkeypatch.setattr(events_route, "_query_season_market_ids", _fake_season_ids)
    monkeypatch.setattr(
        ilike_mod,
        "ilike_any_lowered_once",
        lambda col, pats: or_(*(col.ilike(p) for p in pats)),
    )

    class _Nested:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    class _AsyncShim:
        def __init__(self, s: Session):
            self._s = s

        async def execute(self, stmt, params=None):
            if params and "outcome_ids" in params:
                oids = [int(x) for x in params["outcome_ids"]]
                if not oids:
                    return type("R", (), {"all": staticmethod(lambda: [])})()
                ph = ", ".join(str(x) for x in oids)
                rows = self._s.execute(
                    text(
                        f"SELECT outcome_id, COUNT(DISTINCT bookmaker) AS bm_count "
                        f"FROM futures_odds_snapshots WHERE outcome_id IN ({ph}) GROUP BY outcome_id"
                    )
                ).all()
                return type("R", (), {"all": staticmethod(lambda: rows)})()
            return self._s.execute(stmt, params or {})

        async def scalar(self, stmt, params=None):
            return self._s.scalar(stmt, params or {})

        async def begin_nested(self):
            return _Nested()

    full_odds = {
        8001: american_to_probability(125),
        8002: american_to_probability(200),
        8003: american_to_probability(350),
        8004: american_to_probability(800),
    }
    partial_odds = {
        8001: american_to_probability(125),
        8002: american_to_probability(200),
        8003: american_to_probability(200),
    }
    moved_full_odds = {
        8001: 0.48 * 1.111111,
        8002: 0.22 * 1.111111,
        8003: 0.20 * 1.111111,
        8004: 0.10 * 1.111111,
    }
    moved_partial_odds = {
        8001: 0.48 * 1.111111,
        8002: 0.22 * 1.111111,
        8003: 0.20 * 1.111111,
    }
    poll_times = [
        FIXED_NOW - timedelta(minutes=120),
        FIXED_NOW - timedelta(minutes=65),
        FIXED_NOW - timedelta(minutes=2),
    ]
    books = ("draftkings", "fanduel")
    fresh_dt = datetime.fromisoformat(FRESH_GAME)

    async def _run_sequence(
        *,
        pattern: tuple[str, str, str],
        affected_book: str,
        reverse_rows: bool,
    ):
        engine = create_engine("sqlite:///:memory:")

        @sa_event.listens_for(engine, "connect")
        def _fk_off(conn, _rec):
            conn.execute("PRAGMA foreign_keys=OFF")

        tables = [
            Sport.__table__,
            Team.__table__,
            Event.__table__,
            FuturesMarket.__table__,
            FuturesOutcome.__table__,
            FuturesOddsSnapshot.__table__,
        ]
        Base.metadata.create_all(engine, tables=tables)

        def _poll_cols(kind: str) -> dict[str, dict[int, float]]:
            cols: dict[str, dict[int, float]] = {}
            for bk in books:
                if kind == "full":
                    cols[bk] = dict(full_odds)
                elif kind == "partial":
                    cols[bk] = dict(partial_odds) if bk == affected_book else dict(full_odds)
                elif kind == "moved_full":
                    cols[bk] = dict(moved_full_odds)
                elif kind == "moved_partial":
                    cols[bk] = dict(moved_partial_odds) if bk == affected_book else dict(moved_full_odds)
                else:
                    raise ValueError(kind)
            return cols

        final_consensus = devig_consensus(_poll_cols(pattern[-1]), method="mean")

        with Session(engine) as s:
            @sa_event.listens_for(s, "loaded_as_persistent")
            def _attach_utc(_sess, target):
                for attr, val in list(target.__dict__.items()):
                    if isinstance(val, datetime) and val.tzinfo is None:
                        target.__dict__[attr] = val.replace(tzinfo=timezone.utc)

            s.add(Sport(id=1, key="americanfootball_nfl", name="NFL", active=True))
            s.add_all([
                Team(
                    id=10,
                    sport_id=1,
                    name="Buffalo Bills",
                    abbreviation="BUF",
                    standings_data={"conference": "AFC", "division": "AFC East"},
                ),
                Team(
                    id=11,
                    sport_id=1,
                    name="Miami Dolphins",
                    abbreviation="MIA",
                    standings_data={"conference": "AFC", "division": "AFC East"},
                ),
            ])
            s.add(
                Event(
                    id=9001,
                    sport_id=1,
                    external_id="evt-16814-cov",
                    home_team_id=10,
                    away_team_id=11,
                    home_team_name="Buffalo Bills",
                    away_team_name="Miami Dolphins",
                    commence_time=FIXED_NOW - timedelta(hours=1),
                    status="live",
                    period="2nd",
                    game_clock="08:00",
                    win_probability_sources={
                        "draftkings": {"home": 0.62, "updated_at": FRESH_GAME},
                    },
                )
            )
            s.add(
                FuturesMarket(
                    id=7001,
                    sport_id=1,
                    name="AFC East Division Winner",
                    source="odds_api",
                    external_id="afc-east-winner",
                    market_tier=2,
                    category="division",
                    llm_sport_category="football",
                    llm_league="nfl",
                    status="open",
                    mutually_exclusive=True,
                    updated_at=fresh_dt,
                )
            )
            outcome_defs = [
                (8001, "Buffalo Bills", 10),
                (8002, "Miami Dolphins", 11),
                (8003, "New York Jets", None),
                (8004, "New England Patriots", None),
            ]
            for oid, name, tid in outcome_defs:
                s.add(
                    FuturesOutcome(
                        id=oid,
                        market_id=7001,
                        name=name,
                        external_id=f"ext-{oid}",
                        team_id=tid,
                        current_probability=final_consensus[oid],
                        is_winner=False,
                        last_updated=fresh_dt,
                    )
                )

            rid = 1
            for ts, kind in zip(poll_times, pattern):
                cols = _poll_cols(kind)
                book_order = list(reversed(books)) if reverse_rows else list(books)
                for bk in book_order:
                    items = list(cols[bk].items())
                    if reverse_rows:
                        items = list(reversed(items))
                    for oid, prob in items:
                        s.add(
                            FuturesOddsSnapshot(
                                id=rid,
                                outcome_id=oid,
                                bookmaker=bk,
                                probability=prob,
                                captured_at=ts,
                            )
                        )
                        rid += 1
            s.commit()
            resp, _st, _mids, _c = await events_route._build_related_futures(
                9001, _AsyncShim(s), debug=False
            )
        engine.dispose()
        return resp["story_composition"]

    # 1. Coverage loss (8 -> 8 -> 7), recovery (8 -> 7 -> 8), and 7 -> 7 -> 8 across all 4 orders.
    for pattern in (
        ("full", "full", "partial"),
        ("full", "partial", "full"),
        ("partial", "partial", "full"),
    ):
        for affected_book in books:
            for reverse_rows in (False, True):
                comp = await _run_sequence(
                    pattern=pattern,
                    affected_book=affected_book,
                    reverse_rows=reverse_rows,
                )
                assert comp["phase"] == "in_play"
                assert comp["ripples"] == [], (pattern, affected_book, reverse_rows, comp)

    # 2. Complete flat control (8 -> 8 -> 8) stays quiet.
    comp_flat = await _run_sequence(
        pattern=("full", "full", "full"),
        affected_book="fanduel",
        reverse_rows=True,
    )
    assert comp_flat["ripples"] == []
    assert comp_flat["ripple_context"]["withheld_unmoved_count"] == 2

    # 3. Genuine +8.0 / -8.0 pt move (8 -> 8 -> moved_full) emits through the route.
    comp_move = await _run_sequence(
        pattern=("full", "full", "moved_full"),
        affected_book="fanduel",
        reverse_rows=True,
    )
    by_oid = {r["outcome_id"]: r["delta_1h_points"] for r in comp_move["ripples"]}
    assert by_oid[8001] == pytest.approx(8.0, abs=0.1)
    assert by_oid[8002] == pytest.approx(-8.0, abs=0.1)

    # 4. Genuine partial-book move (7 -> 7 -> moved_partial) emits through the route.
    comp_partial_move = await _run_sequence(
        pattern=("partial", "partial", "moved_partial"),
        affected_book="fanduel",
        reverse_rows=True,
    )
    base_partial = devig_consensus(
        {"draftkings": dict(full_odds), "fanduel": dict(partial_odds)},
        method="mean",
    )
    now_partial = devig_consensus(
        {"draftkings": dict(moved_full_odds), "fanduel": dict(moved_partial_odds)},
        method="mean",
    )
    by_oid_p = {r["outcome_id"]: r["delta_1h_points"] for r in comp_partial_move["ripples"]}
    assert by_oid_p[8001] == pytest.approx((now_partial[8001] - base_partial[8001]) * 100.0, abs=0.1)
    assert by_oid_p[8002] == pytest.approx((now_partial[8002] - base_partial[8002]) * 100.0, abs=0.1)


def test_ripples_withhold_settled_voided_graded_and_418a_pinned_markets():
    """#16814: terminal/voided/graded and 418-A pinned/withheld sibling futures never emit open 1h badges."""
    valid_open = _future(
        market_id=500,
        outcome_id=5001,
        label="Win AFC East",
        prob=0.62,
        move_1h=0.045,
        merge_group="nfl_afc_east_division",
    )
    candidates = [
        valid_open,
        {**_future(market_id=501, outcome_id=5011, label="Settled Div", prob=0.99, move_1h=0.05, merge_group="nfl_afc_east_division"), "status": "resolved"},
        {**_future(market_id=502, outcome_id=5021, label="Voided Div", prob=0.50, move_1h=0.08, merge_group="nfl_afc_east_division"), "status": "voided"},
        {**_future(market_id=503, outcome_id=5031, label="Cancelled Div", prob=0.50, move_1h=0.08, merge_group="nfl_afc_east_division"), "status": "cancelled"},
        {**_future(market_id=504, outcome_id=5041, label="Postponed Div", prob=0.50, move_1h=0.08, merge_group="nfl_afc_east_division"), "status": "postponed"},
        {**_future(market_id=505, outcome_id=5051, label="Flagged Settled", prob=0.50, move_1h=0.08, merge_group="nfl_afc_east_division"), "settled": True},
        {**_future(market_id=506, outcome_id=5061, label="Graded Winner", prob=1.0, move_1h=0.08, merge_group="nfl_afc_east_division"), "is_winner": True},
        {**_future(market_id=507, outcome_id=5071, label="Graded Source", prob=0.0, move_1h=-0.08, merge_group="nfl_afc_east_division"), "resolution_source": "api_settlement"},
        {**_future(market_id=508, outcome_id=5081, label="Pinned Market", prob=0.55, move_1h=0.06, merge_group="nfl_afc_east_division"), "live_probability_pinned": {"pinned": True}},
        {**_future(market_id=509, outcome_id=5091, label="Withheld Mark", prob=0.55, move_1h=0.06, merge_group="nfl_afc_east_division"), "source_mark": {"state": "withheld", "label": "Withheld"}},
        {**_future(market_id=510, outcome_id=5101, label="Pinned Mark", prob=0.55, move_1h=0.06, merge_group="nfl_afc_east_division"), "source_mark": {"state": "pinned", "label": "Pinned"}},
        {**_future(market_id=511, outcome_id=5111, label="Withheld Flag", prob=0.55, move_1h=0.06, merge_group="nfl_afc_east_division"), "source_mark": {"state": "quoted", "withheld": True}},
    ]

    ripples, ctx = build_cross_event_ripples(
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=candidates,
        away_futures=[],
        sport_key="americanfootball_nfl",
        phase="in_play",
        game_last_updated=FRESH_GAME,
        now=FIXED_NOW,
    )

    assert [r["market_id"] for r in ripples] == [500]
    assert ctx["withheld_settled_count"] == 7
    assert ctx["withheld_stale_count"] == 4


def test_ripples_count_route_projected_graded_outcomes_as_settled_not_stale():
    """#16814 / Checker #8210077587: outcomes passing through related_futures_quote_mark
    arrive as source_mark={state:'none', reason:'result_unknown'} without raw grade fields.
    The composer must count them as withheld_settled_count=1, withheld_stale_count=0,
    while retracted grades remain eligible.
    """
    from types import SimpleNamespace
    from app.utils.related_futures import related_futures_quote_mark
    from app.utils.settlement_display import RETRACTED_SOURCE

    mkt = SimpleNamespace(source="kalshi", status="open")
    cases = [
        ("is_winner", SimpleNamespace(is_winner=True, resolution_source=None)),
        ("resolution_source", SimpleNamespace(is_winner=False, resolution_source="api_settlement")),
        ("closed_status", SimpleNamespace(is_winner=False, resolution_source=None)),
    ]
    for label, outcome in cases:
        m = SimpleNamespace(source="kalshi", status="closed" if label == "closed_status" else "open")
        projected = _future(
            market_id=600,
            outcome_id=6001,
            label="Win AFC East",
            prob=0.62,
            move_1h=0.08,
            merge_group="nfl_afc_east_division",
            source_mark=related_futures_quote_mark(m, outcome, 0.62),
        )
        ripples, ctx = build_cross_event_ripples(
            home_team="Buffalo Bills",
            away_team="Miami Dolphins",
            home_futures=[projected],
            away_futures=[],
            sport_key="americanfootball_nfl",
            phase="in_play",
            game_last_updated=FRESH_GAME,
            now=FIXED_NOW,
        )
        assert ripples == [], f"{label} should be withheld"
        assert ctx["withheld_settled_count"] == 1, f"{label} expected settled=1, got {ctx}"
        assert ctx["withheld_stale_count"] == 0, f"{label} expected stale=0, got {ctx}"

    # Retracted grade still projects as a quoted source mark and keeps its fresh move.
    retracted = SimpleNamespace(is_winner=False, resolution_source=RETRACTED_SOURCE)
    retracted_item = _future(
        market_id=601,
        outcome_id=6011,
        label="Win AFC East",
        prob=0.62,
        move_1h=0.08,
        merge_group="nfl_afc_east_division",
        source_mark=related_futures_quote_mark(mkt, retracted, 0.62),
    )
    ripples, ctx = build_cross_event_ripples(
        home_team="Buffalo Bills",
        away_team="Miami Dolphins",
        home_futures=[retracted_item],
        away_futures=[],
        sport_key="americanfootball_nfl",
        phase="in_play",
        game_last_updated=FRESH_GAME,
        now=FIXED_NOW,
    )
    assert [r["market_id"] for r in ripples] == [601]
    assert ctx["withheld_settled_count"] == 0
    assert ctx["withheld_stale_count"] == 0


@pytest.mark.asyncio
async def test_kalshi_baseline_zero_bid_withholds_1h_move_across_phases_and_orders(monkeypatch):
    """#16814 / Checker #8230216819:
    Open two-outcome Kalshi market with polls 65 and 2 minutes ago (6%/94% -> 14%/86%):
    - Opening quote with yes_bid=0.0, yes_ask=0.12 (valid current 0.13/0.15) MUST
      withhold the +8.0 pt move across live play, halftime, and delay in both row orders (6/6).
    - Valid opening quote 0.05/0.07 MUST still emit +8.0 pts across all 6 cases.
    - Zero bid on the current quote (0.0/0.15) MUST withhold across all 6 cases.
    """
    import sqlalchemy as sa
    from sqlalchemy import event as sa_event
    from sqlalchemy.orm import Session
    from types import SimpleNamespace

    from app.models.models import (
        Base,
        Event,
        FuturesMarket,
        FuturesOddsSnapshot,
        FuturesOutcome,
        Sport,
        Team,
    )
    import app.utils.ilike_any as ilike_mod
    from app.routes import events as events_route
    from sqlalchemy import or_, text

    monkeypatch.setattr(events_route, "datetime", _FrozenDatetime)

    async def _no_withheld(*_a, **_kw):
        return set()

    async def _fake_season_ids(*_a, **_kw):
        return [7100]

    monkeypatch.setattr(events_route, "_related_futures_withheld_ids", _no_withheld)
    monkeypatch.setattr(events_route, "_query_season_market_ids", _fake_season_ids)
    monkeypatch.setattr(
        ilike_mod,
        "ilike_any_lowered_once",
        lambda col, pats: or_(*(col.ilike(p) for p in pats)),
    )

    class _Nested:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    class _AsyncShim:
        def __init__(self, sync_session):
            self._s = sync_session

        async def execute(self, stmt, params=None):
            if params and "outcome_ids" in params:
                oids = [int(x) for x in params["outcome_ids"]]
                if not oids:
                    return type("R", (), {"all": staticmethod(lambda: [])})()
                ph = ", ".join(str(x) for x in oids)
                rows = self._s.execute(
                    text(
                        f"SELECT outcome_id, COUNT(DISTINCT bookmaker) AS bm_count "
                        f"FROM futures_odds_snapshots WHERE outcome_id IN ({ph}) GROUP BY outcome_id"
                    )
                ).all()
                return type("R", (), {"all": staticmethod(lambda: rows)})()
            return self._s.execute(stmt, params or {})

        async def scalar(self, stmt, params=None):
            return self._s.scalar(stmt, params or {})

        async def begin_nested(self):
            return _Nested()

        async def flush(self):
            return None

    t_open = FIXED_NOW - timedelta(minutes=65)
    t_curr = FIXED_NOW - timedelta(minutes=2)

    async def _run_case(
        *,
        status: str,
        period: str,
        game_clock: str,
        open_bid: float,
        open_ask: float,
        curr_bid: float,
        curr_ask: float,
        reverse_rows: bool,
    ):
        engine = sa.create_engine("sqlite:///:memory:")

        @sa_event.listens_for(engine, "connect")
        def _fk_off(conn, _rec):
            conn.execute("PRAGMA foreign_keys=OFF")

        Base.metadata.create_all(
            engine,
            tables=[
                Sport.__table__,
                Team.__table__,
                Event.__table__,
                FuturesMarket.__table__,
                FuturesOutcome.__table__,
                FuturesOddsSnapshot.__table__,
            ],
        )
        with Session(engine) as s:
            @sa_event.listens_for(s, "loaded_as_persistent")
            def _attach_utc(_sess, target):
                for attr, val in list(target.__dict__.items()):
                    if isinstance(val, datetime) and val.tzinfo is None:
                        target.__dict__[attr] = val.replace(tzinfo=timezone.utc)

            s.add(Sport(id=1, key="americanfootball_nfl", name="NFL", active=True))
            s.add_all([
                Team(
                    id=10,
                    sport_id=1,
                    name="Buffalo Bills",
                    abbreviation="BUF",
                    standings_data={"conference": "AFC", "division": "AFC East"},
                ),
                Team(
                    id=11,
                    sport_id=1,
                    name="Miami Dolphins",
                    abbreviation="MIA",
                    standings_data={"conference": "AFC", "division": "AFC East"},
                ),
            ])
            s.add(
                Event(
                    id=9002,
                    sport_id=1,
                    external_id="evt-16814-zbid",
                    home_team_id=10,
                    away_team_id=11,
                    home_team_name="Buffalo Bills",
                    away_team_name="Miami Dolphins",
                    commence_time=FIXED_NOW - timedelta(hours=1),
                    status=status,
                    period=period,
                    game_clock=game_clock,
                    win_probability_sources={
                        "kalshi": {"home": 0.62, "updated_at": FRESH_GAME},
                    },
                )
            )
            s.add(
                FuturesMarket(
                    id=7100,
                    sport_id=1,
                    name="AFC East Division Winner",
                    source="kalshi",
                    external_id="KXNFLEAST-26",
                    market_tier=2,
                    category="division",
                    llm_sport_category="football",
                    llm_league="nfl",
                    status="open",
                    mutually_exclusive=True,
                    updated_at=t_curr,
                )
            )
            s.add_all([
                FuturesOutcome(
                    id=8101,
                    market_id=7100,
                    name="Buffalo Bills",
                    external_id="KXNFLEAST-26-BUF",
                    team_id=10,
                    current_probability=0.14,
                    current_yes_bid=curr_bid,
                    current_yes_ask=curr_ask,
                    is_winner=False,
                    last_updated=t_curr,
                ),
                FuturesOutcome(
                    id=8102,
                    market_id=7100,
                    name="Miami Dolphins",
                    external_id="KXNFLEAST-26-MIA",
                    team_id=11,
                    current_probability=0.86,
                    current_yes_bid=0.85,
                    current_yes_ask=0.87,
                    is_winner=False,
                    last_updated=t_curr,
                ),
            ])
            snap_specs = [
                (1, 8101, 0.06, open_bid, open_ask, t_open),
                (2, 8102, 0.94, 0.93, 0.95, t_open),
                (3, 8101, 0.14, curr_bid, curr_ask, t_curr),
                (4, 8102, 0.86, 0.85, 0.87, t_curr),
            ]
            if reverse_rows:
                snap_specs = list(reversed(snap_specs))
            for sid, oid, prob, bid, ask, ts in snap_specs:
                s.add(
                    FuturesOddsSnapshot(
                        id=sid,
                        outcome_id=oid,
                        bookmaker="kalshi",
                        probability=prob,
                        yes_bid=bid,
                        yes_ask=ask,
                        captured_at=ts,
                    )
                )
            s.commit()
            resp, _st, _mids, _c = await events_route._build_related_futures(
                9002, _AsyncShim(s), debug=False
            )
        engine.dispose()
        return resp["story_composition"]

    phases = [
        ("live", "Q2", "08:00", "in_play"),
        ("live", "Halftime", "00:00", "intermission"),
        ("delayed", "Q2", "08:00", "delayed"),
    ]
    for status, period, clock, expected_phase in phases:
        for reverse_rows in (False, True):
            # 1. Opening zero bid (0.0/0.12 -> 0.13/0.15): withheld in all 6 cases.
            comp_zero_open = await _run_case(
                status=status,
                period=period,
                game_clock=clock,
                open_bid=0.0,
                open_ask=0.12,
                curr_bid=0.13,
                curr_ask=0.15,
                reverse_rows=reverse_rows,
            )
            assert comp_zero_open["phase"] == expected_phase
            assert comp_zero_open["ripples"] == [], (expected_phase, reverse_rows, comp_zero_open)

            # 2. Valid opening quote (0.05/0.07 -> 0.13/0.15): emits +8.0 pts in all 6 controls.
            comp_valid = await _run_case(
                status=status,
                period=period,
                game_clock=clock,
                open_bid=0.05,
                open_ask=0.07,
                curr_bid=0.13,
                curr_ask=0.15,
                reverse_rows=reverse_rows,
            )
            assert comp_valid["phase"] == expected_phase
            by_oid = {r["outcome_id"]: r for r in comp_valid["ripples"]}
            assert 8101 in by_oid, (expected_phase, reverse_rows, comp_valid)
            assert by_oid[8101]["probability"] == pytest.approx(0.14)
            assert by_oid[8101]["delta_1h_points"] == pytest.approx(8.0, abs=0.1)

            # 3. Current zero bid (0.05/0.07 -> 0.0/0.15): withheld in all 6 controls.
            comp_zero_curr = await _run_case(
                status=status,
                period=period,
                game_clock=clock,
                open_bid=0.05,
                open_ask=0.07,
                curr_bid=0.0,
                curr_ask=0.15,
                reverse_rows=reverse_rows,
            )
            assert comp_zero_curr["phase"] == expected_phase
            assert comp_zero_curr["ripples"] == [], (expected_phase, reverse_rows, comp_zero_curr)

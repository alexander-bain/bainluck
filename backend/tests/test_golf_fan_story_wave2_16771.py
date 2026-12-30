"""#16771 Wave 2 — Pre-tournament baseline, vs-expectation deltas, and champion recap.

Offline pytest coverage over all four tournament states:
- ``pre_tournament``: populates ``pre_tournament_win_prob`` / ``pre_tournament_rank``
  from pre-tee snapshots or ``opening_probability``; ``vs_expectation_pts`` and
  ``champion_recap`` stay explicit ``None``; missing baseline never fabricates ``0.0``.
- Round 2 ``in_play``: computes ``vs_expectation_pts`` (risers and fallers) strictly
  from winner-market snapshots/openings — ``top_10`` and ``make_cut`` snapshots never
  leak into ``pre_tournament_win_prob``.
- Round 4 tight finish: keeps ``vs_expectation_pts`` distinct from ``movement_1h_points``;
  omitted live win reading (``None``) keeps ``vs_expectation_pts is None``.
- ``settled``: builds factual ``champion_recap`` ("How It Was Won") with pre-tournament
  win %, lowest live in-play win % overcome, and biggest top-10 outperformers; returns
  ``None`` when no historical readings exist (never fabricates ``0%``).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

import app.routes.golf as golf_route
from app.models.models import FuturesOddsSnapshot, FuturesOutcome
from app.utils import golf_live_leaderboard as glb

_REAL_DATETIME = datetime
FIXED_NOW = _REAL_DATETIME(2026, 4, 10, 20, 0, 0, tzinfo=timezone.utc)


class _FrozenDatetimeMeta(type):
    def __instancecheck__(cls, instance):
        return isinstance(instance, _REAL_DATETIME)


class _FrozenDatetime(_REAL_DATETIME, metaclass=_FrozenDatetimeMeta):
    @classmethod
    def now(cls, tz=None):
        return FIXED_NOW if tz is None else FIXED_NOW.astimezone(tz)


def _freeze_clock(monkeypatch) -> None:
    monkeypatch.setattr(golf_route, "datetime", _FrozenDatetime)
    monkeypatch.setattr(glb, "datetime", _FrozenDatetime)


def _create_sqlite_session():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE futures_markets (
                    id INTEGER PRIMARY KEY,
                    source TEXT,
                    external_id TEXT,
                    sport_id INTEGER,
                    event_id INTEGER,
                    name TEXT,
                    description TEXT,
                    category TEXT,
                    llm_sport_category TEXT,
                    market_tier INTEGER,
                    market_type TEXT,
                    llm_gender TEXT,
                    llm_level TEXT,
                    llm_league TEXT,
                    canonical_market_key TEXT,
                    category_tags TEXT,
                    market_tags TEXT,
                    market_metadata TEXT,
                    mutually_exclusive BOOLEAN,
                    commence_time DATETIME,
                    resolution_date DATETIME,
                    expiration_time DATETIME,
                    status TEXT,
                    settled_at DATETIME,
                    group_id TEXT,
                    group_type TEXT,
                    group_position INTEGER,
                    image_url TEXT,
                    image_width INTEGER,
                    image_height INTEGER,
                    hook_description TEXT,
                    hook_generated_at DATETIME,
                    hook_leader_at_generation TEXT,
                    is_editorial_recall BOOLEAN,
                    curation_score_adj INTEGER,
                    volume INTEGER,
                    volume_24h INTEGER,
                    max_movement_24h REAL,
                    open_interest INTEGER,
                    liquidity REAL,
                    volume_updated_at DATETIME,
                    created_at DATETIME,
                    updated_at DATETIME
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE futures_outcomes (
                    id INTEGER PRIMARY KEY,
                    market_id INTEGER,
                    external_id TEXT,
                    name TEXT,
                    team_id INTEGER,
                    current_probability REAL,
                    current_american_odds INTEGER,
                    current_yes_bid REAL,
                    current_yes_ask REAL,
                    opening_probability REAL,
                    opening_american_odds INTEGER,
                    opening_captured_at DATETIME,
                    calibration_probability REAL,
                    probability_change_24h REAL,
                    rank INTEGER,
                    rank_change_24h INTEGER,
                    opening_source TEXT,
                    is_winner BOOLEAN,
                    resolution_source TEXT,
                    volume INTEGER,
                    last_updated DATETIME,
                    price_changed_at DATETIME,
                    volume_24h REAL,
                    volume_24h_at DATETIME
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE futures_odds_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    outcome_id INTEGER,
                    bookmaker TEXT,
                    probability REAL,
                    american_odds INTEGER,
                    yes_bid REAL,
                    yes_ask REAL,
                    last_price REAL,
                    captured_at DATETIME,
                    reading_count INTEGER DEFAULT 1,
                    valid_until DATETIME
                )
                """
            )
        )
    return engine, Session(engine)


class _AsyncResultWrapper:
    def __init__(self, result):
        self._result = result

    def all(self):
        return self._result.all()

    def scalars(self):
        return self._result.scalars()

    def scalar_one_or_none(self):
        return self._result.scalar_one_or_none()


class _AsyncSessionShim:
    def __init__(self, sync_db: Session):
        self._db = sync_db

    async def execute(self, stmt, *args, **kwargs):
        return _AsyncResultWrapper(self._db.execute(stmt, *args, **kwargs))

    async def rollback(self):
        self._db.rollback()


def _seed_market(sync_db: Session, *, mid: int, ext_id: str, name: str, status: str = "open"):
    sync_db.execute(
        text(
            "INSERT INTO futures_markets (id, source, external_id, name, status, mutually_exclusive) "
            "VALUES (:id, 'datagolf', :ext, :name, :status, :me)"
        ),
        {"id": mid, "ext": ext_id, "name": name, "status": status, "me": 1 if ext_id.endswith(":win") else 0},
    )


def _tournament(
    *,
    schedule_status: str,
    start_offset_days: int,
    end_offset_days: int,
    golfers: list[dict],
    live_meta: dict | None = None,
    champion: str | None = None,
    market_ids: list[int] | None = None,
    market_names: list[str] | None = None,
) -> dict:
    start_d = (FIXED_NOW + timedelta(days=start_offset_days)).date().isoformat()
    end_d = (FIXED_NOW + timedelta(days=end_offset_days)).date().isoformat()
    return {
        "name": "Wave Two Classic",
        "slug": "wave-two-classic",
        "key": "wave_two_classic",
        "is_major": False,
        "is_womens": False,
        "start_date": start_d,
        "end_date": end_d,
        "venue": "Harbor Links",
        "location": "Monterey, CA",
        "schedule_status": schedule_status,
        "champion": champion,
        "commence_time": f"{start_d}T12:00:00+00:00",
        "resolution_date": f"{end_d}T23:59:59+00:00",
        "market_ids": market_ids or [101],
        "market_names": market_names or ["Wave Two Classic - Winner"],
        "market_sources": ["datagolf"],
        "golfers": golfers,
        "_all_golfers": golfers,
        "h2h_matchups": [],
        **({"_live_metadata": live_meta} if live_meta is not None else {}),
    }


@pytest.mark.asyncio
async def test_pre_tournament_baseline_and_missing_safety(monkeypatch):
    _freeze_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market(sync_db, mid=101, ext_id="datagolf:pga:99:win", name="Wave Two Classic - Winner")
        tee_time = _REAL_DATETIME.fromisoformat(
            f"{(FIXED_NOW + timedelta(days=3)).date().isoformat()}T12:00:00+00:00"
        )
        sync_db.add_all(
            [
                FuturesOutcome(id=1, market_id=101, external_id="dg_1", name="Alpha Golfer", current_probability=0.25, opening_probability=0.20),
                FuturesOutcome(id=2, market_id=101, external_id="dg_2", name="Beta Golfer", current_probability=0.10, opening_probability=0.10),
                FuturesOutcome(id=3, market_id=101, external_id="dg_3", name="No Baseline Golfer", current_probability=0.04, opening_probability=None),
                # Snapshot right before tee-off overrides opening_probability.
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=0.28, captured_at=tee_time - timedelta(hours=2)),
            ]
        )
        sync_db.commit()

        golfers = [
            {"name": "Alpha Golfer", "probability": 0.25, "rank": 1, "sources": {"datagolf_model": 0.25}},
            {"name": "Beta Golfer", "probability": 0.10, "rank": 2, "sources": {"datagolf_model": 0.10}},
            {"name": "No Baseline Golfer", "probability": 0.04, "rank": 3, "sources": {"datagolf_model": 0.04}},
        ]
        tourn = _tournament(schedule_status="upcoming", start_offset_days=3, end_offset_days=6, golfers=golfers)
        payload = await golf_route.get_golf_tournament(
            slug="wave-two-classic",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [tourn], "biggest_movers": [], "pga_schedule": []},
        )

        assert payload["tournament"]["live_state"] == "pre_tournament"
        assert payload["tournament"]["champion_recap"] is None

        by_name = {g["name"]: g for g in payload["golfers"]}
        assert by_name["Alpha Golfer"]["pre_tournament_win_prob"] == 28.0
        assert by_name["Alpha Golfer"]["pre_tournament_rank"] == 1
        assert by_name["Alpha Golfer"]["vs_expectation_pts"] is None

        assert by_name["Beta Golfer"]["pre_tournament_win_prob"] == 10.0
        assert by_name["Beta Golfer"]["pre_tournament_rank"] == 2
        assert by_name["Beta Golfer"]["vs_expectation_pts"] is None

        # Missing baseline must stay explicit None — never fabricated 0%.
        assert by_name["No Baseline Golfer"]["pre_tournament_win_prob"] is None
        assert by_name["No Baseline Golfer"]["pre_tournament_rank"] is None
        assert by_name["No Baseline Golfer"]["vs_expectation_pts"] is None
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_round_2_deltas_ignore_placement_market_snapshots(monkeypatch):
    _freeze_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market(sync_db, mid=101, ext_id="datagolf:pga:99:win", name="Wave Two Classic - Winner")
        _seed_market(sync_db, mid=102, ext_id="datagolf:pga:99:top_10", name="Wave Two Classic - Top 10 Finish")
        _seed_market(sync_db, mid=103, ext_id="datagolf:pga:99:make_cut", name="Wave Two Classic - Make the Cut")

        tee_time = _REAL_DATETIME.fromisoformat(
            f"{(FIXED_NOW - timedelta(days=1)).date().isoformat()}T12:00:00+00:00"
        )
        sync_db.add_all(
            [
                FuturesOutcome(id=1, market_id=101, external_id="dg_1", name="Favorite Faller", current_probability=0.14, opening_probability=0.26),
                FuturesOutcome(id=2, market_id=101, external_id="dg_2", name="Sleeper Riser", current_probability=0.21, opening_probability=0.05),
                # Placement outcomes with much higher pre-tee probabilities MUST NOT contaminate winner baseline.
                FuturesOutcome(id=10, market_id=102, external_id="dg_2", name="Sleeper Riser", current_probability=0.68, opening_probability=0.72),
                FuturesOutcome(id=11, market_id=103, external_id="dg_2", name="Sleeper Riser", current_probability=0.95, opening_probability=0.90),
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=0.26, captured_at=tee_time - timedelta(hours=3)),
                FuturesOddsSnapshot(outcome_id=2, bookmaker="datagolf_model", probability=0.05, captured_at=tee_time - timedelta(hours=3)),
                FuturesOddsSnapshot(outcome_id=10, bookmaker="datagolf_model", probability=0.75, captured_at=tee_time - timedelta(hours=1)),
                FuturesOddsSnapshot(outcome_id=11, bookmaker="datagolf_model", probability=0.92, captured_at=tee_time - timedelta(hours=1)),
            ]
        )
        sync_db.commit()

        golfers = [
            {"name": "Favorite Faller", "probability": 0.14, "rank": 2, "sources": {"datagolf_model": 0.14}},
            {"name": "Sleeper Riser", "probability": 0.21, "rank": 1, "sources": {"datagolf_model": 0.21}},
        ]
        live_meta = {
            "current_round": 2,
            "cut_line_score": "E",
            "cut_line_status": "projected",
            "leaderboard_updated_at": FIXED_NOW.isoformat(),
            "leaderboard": [
                {"dg_id": 1, "name": "Favorite Faller", "position": "T32", "total_score": -1, "today_score": 2, "thru": "11", "current_round": 2, "make_cut": 0.58},
                {"dg_id": 2, "name": "Sleeper Riser", "position": "1", "total_score": -9, "today_score": -5, "thru": "12", "current_round": 2, "make_cut": 0.99},
                # Omitted live reading stays explicit None for vs_expectation_pts too.
                {"dg_id": 3, "name": "Omitted Player", "position": "T45", "total_score": 0, "today_score": 0, "thru": "8", "current_round": 2, "win": None, "make_cut": 0.51},
            ],
        }
        tourn = _tournament(
            schedule_status="in-progress",
            start_offset_days=-1,
            end_offset_days=2,
            golfers=golfers,
            live_meta=live_meta,
            market_ids=[101, 102, 103],
            market_names=[
                "Wave Two Classic - Winner",
                "Wave Two Classic - Top 10 Finish",
                "Wave Two Classic - Make the Cut",
            ],
        )
        payload = await golf_route.get_golf_tournament(
            slug="wave-two-classic",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [tourn], "biggest_movers": [], "pga_schedule": []},
        )
        by_name = {g["name"]: g for g in payload["golfers"]}
        assert by_name["Favorite Faller"]["pre_tournament_win_prob"] == 26.0
        assert by_name["Favorite Faller"]["pre_tournament_rank"] == 1
        assert by_name["Favorite Faller"]["vs_expectation_pts"] == pytest.approx(-12.0)

        assert by_name["Sleeper Riser"]["pre_tournament_win_prob"] == 5.0
        assert by_name["Sleeper Riser"]["pre_tournament_rank"] == 2
        assert by_name["Sleeper Riser"]["vs_expectation_pts"] == pytest.approx(16.0)

        assert by_name["Omitted Player"]["probability"] is None
        assert by_name["Omitted Player"]["pre_tournament_win_prob"] is None
        assert by_name["Omitted Player"]["vs_expectation_pts"] is None
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_round_4_vs_expectation_distinct_from_1h_movement(monkeypatch):
    _freeze_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market(sync_db, mid=101, ext_id="datagolf:pga:99:win", name="Wave Two Classic - Winner")
        tee_time = _REAL_DATETIME.fromisoformat(
            f"{(FIXED_NOW - timedelta(days=3)).date().isoformat()}T12:00:00+00:00"
        )
        sync_db.add_all(
            [
                FuturesOutcome(id=1, market_id=101, external_id="dg_1", name="Charge Leader", current_probability=0.52),
                FuturesOutcome(id=2, market_id=101, external_id="dg_2", name="Early Favorite", current_probability=0.34),
                # Pre-tee baselines: Charge 0.08, Early Favorite 0.40
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=0.08, captured_at=tee_time - timedelta(hours=1)),
                FuturesOddsSnapshot(outcome_id=2, bookmaker="datagolf_model", probability=0.40, captured_at=tee_time - timedelta(hours=1)),
                # 1h ago: Charge 0.42 (+10.0 pts in 1h, +44.0 pts vs pre), Early Fav 0.36 (-2.0 pts in 1h, -6.0 pts vs pre)
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=0.42, captured_at=FIXED_NOW - timedelta(minutes=60)),
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=0.52, captured_at=FIXED_NOW),
                FuturesOddsSnapshot(outcome_id=2, bookmaker="datagolf_model", probability=0.36, captured_at=FIXED_NOW - timedelta(minutes=60)),
                FuturesOddsSnapshot(outcome_id=2, bookmaker="datagolf_model", probability=0.34, captured_at=FIXED_NOW),
            ]
        )
        sync_db.commit()

        golfers = [
            {"name": "Charge Leader", "probability": 0.52, "rank": 1, "sources": {"datagolf_model": 0.52}},
            {"name": "Early Favorite", "probability": 0.34, "rank": 2, "sources": {"datagolf_model": 0.34}},
        ]
        live_meta = {
            "current_round": 4,
            "cut_line_score": 0,
            "cut_line_status": "final",
            "leaderboard_updated_at": FIXED_NOW.isoformat(),
            "leaderboard": [
                {"dg_id": 1, "name": "Charge Leader", "position": "1", "total_score": -14, "today_score": -5, "thru": "16", "current_round": 4},
                {"dg_id": 2, "name": "Early Favorite", "position": "2", "total_score": -13, "today_score": -1, "thru": "16", "current_round": 4},
            ],
        }
        tourn = _tournament(schedule_status="in-progress", start_offset_days=-3, end_offset_days=0, golfers=golfers, live_meta=live_meta)
        payload = await golf_route.get_golf_tournament(
            slug="wave-two-classic",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [tourn], "biggest_movers": [], "pga_schedule": []},
        )
        by_name = {g["name"]: g for g in payload["golfers"]}
        charge = by_name["Charge Leader"]
        assert charge["vs_expectation_pts"] == pytest.approx(44.0)
        assert charge["movement_1h_points"] != charge["vs_expectation_pts"]
        assert payload["tournament"]["champion_recap"] is None
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_settled_champion_recap_with_history_and_missing_history(monkeypatch):
    _freeze_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market(sync_db, mid=101, ext_id="datagolf:pga:99:win", name="Wave Two Classic - Winner", status="resolved")
        tee_time = _REAL_DATETIME.fromisoformat(
            f"{(FIXED_NOW - timedelta(days=5)).date().isoformat()}T12:00:00+00:00"
        )
        sync_db.add_all(
            [
                FuturesOutcome(id=1, market_id=101, external_id="dg_1", name="Underdog Champ", current_probability=1.0, opening_probability=0.03),
                FuturesOutcome(id=2, market_id=101, external_id="dg_2", name="Top Favorite", current_probability=0.0, opening_probability=0.30),
                FuturesOutcome(id=3, market_id=101, external_id="dg_3", name="Longshot Five", current_probability=0.0, opening_probability=0.015),
                # Pre-tee baseline snapshots
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=0.04, captured_at=tee_time - timedelta(hours=2)),
                FuturesOddsSnapshot(outcome_id=2, bookmaker="datagolf_model", probability=0.32, captured_at=tee_time - timedelta(hours=2)),
                FuturesOddsSnapshot(outcome_id=3, bookmaker="datagolf_model", probability=0.015, captured_at=tee_time - timedelta(hours=2)),
                # In-play champion readings (0.012 lowest in-play overcome; ignore exact 0.0 and 1.0)
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=0.0, captured_at=tee_time + timedelta(hours=5)),
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=0.012, captured_at=tee_time + timedelta(hours=24)),
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=0.22, captured_at=tee_time + timedelta(hours=48)),
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=1.0, captured_at=tee_time + timedelta(hours=72)),
            ]
        )
        sync_db.commit()

        settled_golfers = [
            {"name": "Underdog Champ", "probability": 1.0, "rank": 1, "is_winner": True, "position": "1", "total_score": -15, "sources": {"datagolf_model": 1.0}},
            {"name": "Top Favorite", "probability": 0.0, "rank": 2, "is_winner": False, "position": "T2", "total_score": -13, "sources": {"datagolf_model": 0.0}},
            {"name": "Longshot Five", "probability": 0.0, "rank": 3, "is_winner": False, "position": "T5", "total_score": -10, "sources": {"datagolf_model": 0.0}},
        ]
        tourn = _tournament(
            schedule_status="completed",
            champion="Underdog Champ",
            start_offset_days=-5,
            end_offset_days=-2,
            golfers=settled_golfers,
        )
        payload = await golf_route.get_golf_tournament(
            slug="wave-two-classic",
            db=_AsyncSessionShim(sync_db),
            golf_data={"tournaments": [tourn], "biggest_movers": [], "pga_schedule": []},
        )
        recap = payload["tournament"]["champion_recap"]
        assert recap is not None
        assert recap["champion"] == "Underdog Champ"
        assert recap["pre_tournament_win_prob"] == 4.0
        assert recap["pre_tournament_rank"] == 2
        assert recap["lowest_in_play_win_prob"] == 1.2
        assert [p["name"] for p in recap["top_outperformers"]] == ["Longshot Five", "Underdog Champ"]
    finally:
        sync_db.close()
        engine.dispose()

    # Zero-history settled control: champion_recap MUST be None (never fabricated 0%).
    engine2, sync_db2 = _create_sqlite_session()
    try:
        _seed_market(sync_db2, mid=201, ext_id="datagolf:pga:99:win", name="Wave Two Classic - Winner", status="resolved")
        sync_db2.commit()
        empty_tourn = _tournament(
            schedule_status="completed",
            champion="Unknown Champ",
            start_offset_days=-5,
            end_offset_days=-2,
            market_ids=[201],
            golfers=[{"name": "Unknown Champ", "probability": 1.0, "rank": 1, "is_winner": True, "position": "1", "sources": {"datagolf_model": 1.0}}],
        )
        empty_payload = await golf_route.get_golf_tournament(
            slug="wave-two-classic",
            db=_AsyncSessionShim(sync_db2),
            golf_data={"tournaments": [empty_tourn], "biggest_movers": [], "pga_schedule": []},
        )
        assert empty_payload["tournament"]["champion_recap"] is None
    finally:
        sync_db2.close()
        engine2.dispose()


# ---------------------------------------------------------------------------
# Checker 8137574349: two DataGolf ids with one spelling keep their own opening.
# ---------------------------------------------------------------------------

from tests.test_golf_live_leaderboard_16769 import (  # noqa: E402
    _FieldPollHarness,
    _invented_field,
)

_TWIN_A, _TWIN_B = 7001, 7002


class _OpeningHarness(_FieldPollHarness):
    """The field poll, with an opening probability stored on chosen winner rows."""

    def __init__(self, monkeypatch, players, openings: dict[int, float]):
        super().__init__(monkeypatch, players)
        self._openings = openings
        for dg, opening in openings.items():
            self.rows[(901, f"dg_{dg}")].opening_probability = opening

    def _store(self, stored_order):
        super()._store(stored_order)
        for dg, opening in self._openings.items():
            self.sync_db.execute(
                text(
                    "UPDATE futures_outcomes SET opening_probability = :p "
                    "WHERE market_id = 901 AND external_id = :ext"
                ),
                {"p": opening, "ext": f"dg_{dg}"},
            )
        self.sync_db.commit()
        self.sync_db.expire_all()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name_a,name_b",
    [("Hárbor, Cam", "Harbor, Cam"), ("Harbor, Cam", "Harbor, Cam"), ("Harbor Jr., Cam", "Harbor, Cam")],
    ids=["accent", "one-spelling", "suffix-control"],
)
@pytest.mark.parametrize("stored_reversed", [False, True], ids=["stored", "stored-reversed"])
@pytest.mark.parametrize("provider_reversed", [False, True], ids=["provider", "provider-reversed"])
async def test_two_ids_with_one_spelling_keep_their_own_opening_and_change(
    monkeypatch, name_a, name_b, stored_reversed, provider_reversed
):
    """Twelve players; two ids whose names differ by an accent, or not at all.

    Openings are 10% and 50%; the other ten have none. Polled at 35% / 25%, a
    delay at 60% / missing, then 20% / 40%. Each keeps his own opening, rank and
    change (+10 and -10 at the end), in every stored and provider order.
    """
    field = _invented_field(10)
    players = {_TWIN_A: name_a, _TWIN_B: name_b, **field}
    harness = _OpeningHarness(monkeypatch, players, {_TWIN_A: 0.10, _TWIN_B: 0.50})
    ids = list(players)
    provider_order = list(reversed(ids)) if provider_reversed else ids
    stored_order = list(reversed(ids)) if stored_reversed else ids
    others = {dg: {"win": 0.04} for dg in field}

    async def poll(a, b, delayed=False):
        readings = {**others, _TWIN_A: {"win": a} if a is not None else {}, _TWIN_B: {"win": b} if b is not None else {}}
        detail, _board = await harness.poll(
            readings, provider_order=provider_order, stored_order=stored_order, delayed=delayed
        )
        rows = {g["dg_id"]: g for g in detail["golfers"]}
        assert len(rows) == len(detail["golfers"]) == 12
        return rows

    def check(rows, a, b):
        for dg, win, opening, rank in ((_TWIN_A, a, 10.0, 2), (_TWIN_B, b, 50.0, 1)):
            row = rows[dg]
            assert row["pre_tournament_win_prob"] == pytest.approx(opening), (dg, row["pre_tournament_win_prob"])
            assert row["pre_tournament_rank"] == rank, (dg, row["pre_tournament_rank"])
            if win is None:
                assert row["probability"] is None and row["vs_expectation_pts"] is None
            else:
                assert row["probability"] == pytest.approx(win)
                assert row["vs_expectation_pts"] == pytest.approx(win * 100 - opening), (dg, row["vs_expectation_pts"])
        for dg in field:
            assert rows[dg]["pre_tournament_win_prob"] is None
            assert rows[dg]["pre_tournament_rank"] is None
            assert rows[dg]["vs_expectation_pts"] is None

    try:
        check(await poll(0.35, 0.25), 0.35, 0.25)
        check(await poll(0.60, None, delayed=True), 0.60, None)
        rows = await poll(0.20, 0.40)
        check(rows, 0.20, 0.40)
        assert rows[_TWIN_A]["vs_expectation_pts"] == pytest.approx(10.0)
        assert rows[_TWIN_B]["vs_expectation_pts"] == pytest.approx(-10.0)
    finally:
        harness.close()


@pytest.mark.asyncio
async def test_a_spelling_two_ids_share_is_no_baseline_key(monkeypatch):
    """The loader files twins under their ids, a venue's row for that name nowhere.

    A name only one player carries keeps its name key and its average across
    sources, exactly as before. A settled champion whose name two ids share has
    no in-play low: the champion is known by name and the name says neither.
    """
    _freeze_clock(monkeypatch)
    engine, sync_db = _create_sqlite_session()
    try:
        _seed_market(sync_db, mid=901, ext_id="datagolf:pga:14:win", name="Masters Tournament - Winner")
        _seed_market(sync_db, mid=906, ext_id="pm-masters", name="Masters Tournament - Winner")
        sync_db.add_all(
            [
                FuturesOutcome(id=1, market_id=901, external_id="dg_1", name="Cam Harbor", opening_probability=0.10),
                FuturesOutcome(id=2, market_id=901, external_id="dg_2", name="Cam Harbor", opening_probability=None),
                FuturesOutcome(id=3, market_id=901, external_id="dg_3", name="Dale Whitlock", opening_probability=0.20),
                # A venue lists one "Cam Harbor": it could be either of the two.
                FuturesOutcome(id=4, market_id=906, external_id="pm-a", name="Cam Harbor", opening_probability=0.90),
                FuturesOutcome(id=5, market_id=906, external_id="pm-b", name="Dale Whitlock", opening_probability=0.30),
            ]
        )
        in_play = FIXED_NOW - timedelta(hours=6)
        sync_db.add_all(
            [
                FuturesOddsSnapshot(outcome_id=1, bookmaker="datagolf_model", probability=0.02, captured_at=in_play),
                FuturesOddsSnapshot(outcome_id=3, bookmaker="datagolf_model", probability=0.07, captured_at=in_play),
            ]
        )
        sync_db.commit()

        async def load(champion):
            tournament = {
                "champion": champion,
                "start_date": (FIXED_NOW - timedelta(days=3)).date().isoformat(),
                "commence_time": (FIXED_NOW - timedelta(days=3)).isoformat(),
                "resolution_date": (FIXED_NOW - timedelta(hours=1)).isoformat(),
            }
            return await golf_route._load_golf_expectation_context(
                tournament=tournament,
                live_state="settled",
                live_meta={},
                winner_market_ids=[901, 906],
                db=_AsyncSessionShim(sync_db),
            )

        baselines, low = await load("Dale Whitlock")
        assert baselines == {"dg:1": pytest.approx(0.10), "dale whitlock": pytest.approx(0.25)}
        assert low == pytest.approx(0.07)

        baselines, low = await load("Cam Harbor")
        assert "cam harbor" not in baselines and "dg:2" not in baselines
        assert low is None
    finally:
        sync_db.close()
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name_a,name_b",
    [
        ("Harbor, Cam", "Harbor, Cam"),
        ("Hárbor, Cam", "Harbor, Cam"),
        ("Harbor Jr., Cam", "Harbor, Cam"),
    ],
    ids=["identical", "accent", "suffix-control"],
)
@pytest.mark.parametrize("reverse_order", [False, True], ids=["forward", "reversed"])
async def test_champion_recap_omits_ambiguous_opening_and_rank(name_a, name_b, reverse_order):
    """Checker #8139209348 / Coordinator #8139227945: when two distinct players
    share a spelling (identical or accent-folded) with no unique is_winner mark,
    _build_champion_recap MUST omit opening & favorite rank instead of picking
    the first stored row. Distinct-suffix control stays stable in both orders.
    """
    from app.utils import golf_live_leaderboard as glb

    disp_a = glb.normalize_golfer_display_name_with_suffix(name_a)
    disp_b = glb.normalize_golfer_display_name_with_suffix(name_b)
    pair = [
        {
            "dg_id": 7001,
            "name": disp_a,
            "position": "1",
            "total_score_display": "-12",
            "pre_tournament_win_prob": 10.0,
            "pre_tournament_rank": 2,
            "is_winner": None,
        },
        {
            "dg_id": 7002,
            "name": disp_b,
            "position": "2",
            "total_score_display": "-11",
            "pre_tournament_win_prob": 50.0,
            "pre_tournament_rank": 1,
            "is_winner": None,
        },
    ]
    others = [
        {
            "dg_id": 8000 + i,
            "name": f"Field Player {i}",
            "position": str(3 + i),
            "total_score_display": "-5",
            "pre_tournament_win_prob": None,
            "pre_tournament_rank": None,
            "is_winner": None,
        }
        for i in range(10)
    ]
    golfers = (list(reversed(pair)) if reverse_order else pair) + others
    recap = glb._build_champion_recap(
        champion=disp_a,
        golfers=golfers,
        champion_lowest_in_play_prob=None,
    )
    if name_a == "Harbor Jr., Cam":
        assert recap is not None
        assert recap["pre_tournament_win_prob"] == 10.0
        assert recap["pre_tournament_rank"] == 2
    else:
        assert recap is None or (
            recap["pre_tournament_win_prob"] is None and recap["pre_tournament_rank"] is None
        )


def test_related_futures_preserves_graded_zero_and_is_winner():
    """Checker #8169974376: golf.py settled schedule fallback must preserve graded 0.0
    (never coerce 0 to None) and include explicit is_winner settlement proof."""
    import inspect
    from app.routes import golf as golf_route

    src = inspect.getsource(golf_route)
    assert 'round(float(o.current_probability), 4) if o.current_probability is not None else None' in src
    assert 'round(float(o.current_probability), 4) if o.current_probability else None' not in src
    assert '"is_winner": o.is_winner if isinstance(getattr(o, "is_winner", None), bool) else None' in src

    # Behavioral check on the exact mapping expression for both outcome orders.
    class _FakeOutcome:
        def __init__(self, name, prob, is_winner):
            self.name = name
            self.current_probability = prob
            self.current_american_odds = None
            self.is_winner = is_winner

    for pair in (
        [_FakeOutcome("Yes", 1.0, True), _FakeOutcome("No", 0.0, False)],
        [_FakeOutcome("No", 0.0, False), _FakeOutcome("Yes", 1.0, True)],
        [_FakeOutcome("Yes", 0.0, False), _FakeOutcome("No", 1.0, True)],
        [_FakeOutcome("No", 1.0, True), _FakeOutcome("Yes", 0.0, False)],
    ):
        mapped = [
            {
                "name": o.name,
                "probability": round(float(o.current_probability), 4) if o.current_probability is not None else None,
                "is_winner": o.is_winner if isinstance(getattr(o, "is_winner", None), bool) else None,
            }
            for o in pair
        ]
        assert {m["probability"] for m in mapped} == {0.0, 1.0}
        assert all(isinstance(m["is_winner"], bool) for m in mapped)
        assert sum(1 for m in mapped if m["is_winner"]) == 1

    ungraded = [
        {
            "name": o.name,
            "probability": round(float(o.current_probability), 4) if o.current_probability is not None else None,
            "is_winner": o.is_winner if isinstance(getattr(o, "is_winner", None), bool) else None,
        }
        for o in [_FakeOutcome("Yes", 0.99996, None), _FakeOutcome("No", 0.00004, None)]
    ]
    assert ungraded[0]["probability"] == 1.0
    assert ungraded[1]["probability"] == 0.0
    assert all(m["is_winner"] is None for m in ungraded)


def test_expectation_context_full_final_day_no_cap_and_raw_recap_low():
    """Coordinator #8173462145 & Checker #8173561735:
    1. _load_golf_expectation_context uses SQL min() with no limit(2000).
    2. _enrich_with_schedule preserves actual_resolution_date so final-round
       readings stay included while post-close readings stay excluded.
    3. _build_champion_recap preserves lowest_in_play_win_prob_raw for 0.0001..0.0004
       and 0.9996..0.9999 so HowItWasWonPanel renders <1% / >99%.
    """
    import inspect
    from app.routes import golf as golf_route

    loader_src = inspect.getsource(golf_route._load_golf_expectation_context)
    assert ".limit(2000)" not in loader_src
    assert "sqlfunc.min(FuturesOddsSnapshot.probability)" in loader_src
    assert "actual_resolution_date" in loader_src

    sched_src = inspect.getsource(golf_route._enrich_with_schedule)
    assert 't.setdefault' in sched_src or 'actual_resolution_date' in sched_src

    # Verify _enrich_with_schedule preserves a non-midnight actual close.
    tourn = {
        "key": "test_open",
        "name": "Test Open",
        "resolution_date": "2026-07-19T22:00:00+00:00",
    }
    golf_route._enrich_with_schedule(
        [tourn],
        {"test_open": {"end_date": "2026-07-19T00:00:00+00:00", "status": "completed"}},
    )
    assert tourn["resolution_date"] == "2026-07-19T00:00:00+00:00"
    assert tourn["actual_resolution_date"] == "2026-07-19T22:00:00+00:00"

    # Verify raw precision survives _build_champion_recap for all 8 boundary values.
    for p in (0.0001, 0.0002, 0.0003, 0.0004, 0.9996, 0.9997, 0.9998, 0.9999):
        recap = glb._build_champion_recap(
            champion="Champ One",
            golfers=[{"name": "Champ One", "position": "1", "is_winner": True}],
            champion_lowest_in_play_prob=p,
        )
        assert recap is not None
        assert recap["lowest_in_play_win_prob_raw"] == p


@pytest.mark.asyncio
async def test_expectation_context_sqlite_no_2000_cap_and_final_day_bounds():
    """Real SQLite check for Checker #8173561735 & Coordinator #8173462145:
    - >2,000 in-play snapshots find the true minimum in BOTH insertion orders.
    - Non-midnight actual_resolution_date includes pre-close readings and excludes post-close readings.
    - Midnight-UTC scheduled resolution_date extends through the end of that final day.
    """
    start = _REAL_DATETIME(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc)
    actual_close = _REAL_DATETIME(2026, 7, 19, 22, 0, 0, tzinfo=timezone.utc)
    post_close = _REAL_DATETIME(2026, 7, 19, 23, 0, 0, tzinfo=timezone.utc)
    in_final_day = _REAL_DATETIME(2026, 7, 19, 17, 0, 0, tzinfo=timezone.utc)

    for min_first in (True, False):
        _engine, session = _create_sqlite_session()
        session.add(
            FuturesOutcome(
                id=1,
                market_id=10,
                external_id="dg:1",
                name="Champ One",
                opening_probability=0.12,
                current_probability=1.0,
                is_winner=True,
            )
        )
        rows = []
        if min_first:
            rows.append(
                FuturesOddsSnapshot(
                    outcome_id=1,
                    bookmaker="b",
                    probability=0.0003,
                    captured_at=in_final_day,
                )
            )
        for i in range(2100):
            rows.append(
                FuturesOddsSnapshot(
                    outcome_id=1,
                    bookmaker="b",
                    probability=0.40,
                    captured_at=start + timedelta(minutes=i + 1),
                )
            )
        if not min_first:
            rows.append(
                FuturesOddsSnapshot(
                    outcome_id=1,
                    bookmaker="b",
                    probability=0.0003,
                    captured_at=in_final_day,
                )
            )
        # Post-close reading must be excluded when actual_resolution_date is known.
        rows.append(
            FuturesOddsSnapshot(
                outcome_id=1,
                bookmaker="b",
                probability=0.0001,
                captured_at=post_close,
            )
        )
        session.add_all(rows)
        session.commit()
        adb = _AsyncSessionShim(session)

        tourn_actual = {
            "champion": "Champ One",
            "start_date": start.date().isoformat(),
            "commence_time": start.isoformat(),
            "resolution_date": "2026-07-19T00:00:00+00:00",
            "actual_resolution_date": actual_close.isoformat(),
        }
        _baselines, champ_low = await golf_route._load_golf_expectation_context(
            tournament=tourn_actual,
            live_state="settled",
            live_meta={},
            winner_market_ids=[10],
            db=adb,
        )
        assert champ_low == pytest.approx(0.0003)

        # Without actual_resolution_date, midnight UTC extends to 23:59:59.999999 UTC.
        tourn_sched = {
            "champion": "Champ One",
            "start_date": start.date().isoformat(),
            "commence_time": start.isoformat(),
            "resolution_date": "2026-07-19T00:00:00+00:00",
        }
        _baselines2, champ_low_full_day = await golf_route._load_golf_expectation_context(
            tournament=tourn_sched,
            live_state="settled",
            live_meta={},
            winner_market_ids=[10],
            db=adb,
        )
        assert champ_low_full_day == pytest.approx(0.0001)
        session.close()


@pytest.mark.asyncio
async def test_completed_fallback_preserves_actual_resolution_date_listed_vs_reopened():
    """Listed vs reopened (_build_completed_tournament) parity across both schedule
    date formats ('YYYY-MM-DD' and 'YYYY-MM-DDT00:00:00+00:00') and both insertion
    orders: a 4 PM PT (23:00 UTC) post-close reading after a 3 PM PT (22:00 UTC)
    close must never change Lowest Live Win % after leaving the active listing.
    """
    from types import SimpleNamespace

    start = _REAL_DATETIME(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc)
    actual_close = _REAL_DATETIME(2026, 7, 19, 22, 0, 0, tzinfo=timezone.utc)  # 3 PM PT
    in_play_low = _REAL_DATETIME(2026, 7, 19, 17, 0, 0, tzinfo=timezone.utc)   # 10 AM PT
    post_close = _REAL_DATETIME(2026, 7, 19, 23, 0, 0, tzinfo=timezone.utc)    # 4 PM PT

    for sched_end in ("2026-07-19", "2026-07-19T00:00:00+00:00"):
        for min_first in (True, False):
            _engine, session = _create_sqlite_session()
            market_row = SimpleNamespace(
                id=10,
                source="kalshi",
                external_id="KXPGATOUR-TESTOPEN26",
                name="Test Open Winner",
                market_type="field",
                mutually_exclusive=True,
                status="resolved",
                commence_time=start,
                resolution_date=actual_close,
                settled_at=actual_close,
                market_metadata={},
                outcomes=[
                    SimpleNamespace(
                        id=1,
                        name="Champ One",
                        external_id="dg:1",
                        current_probability=1.0,
                        opening_probability=0.12,
                        is_winner=True,
                        resolution_source="kalshi",
                        current_american_odds=None,
                    ),
                    SimpleNamespace(
                        id=2,
                        name="Runner Up",
                        external_id="dg:2",
                        current_probability=0.0,
                        opening_probability=0.18,
                        is_winner=False,
                        resolution_source="kalshi",
                        current_american_odds=None,
                    ),
                ],
            )
            session.add_all(
                [
                    FuturesOutcome(
                        id=1,
                        market_id=10,
                        external_id="dg:1",
                        name="Champ One",
                        opening_probability=0.12,
                        current_probability=1.0,
                        is_winner=True,
                    ),
                    FuturesOutcome(
                        id=2,
                        market_id=10,
                        external_id="dg:2",
                        name="Runner Up",
                        opening_probability=0.18,
                        current_probability=0.0,
                        is_winner=False,
                    ),
                ]
            )
            snaps = (
                [
                    FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.0003, captured_at=in_play_low),
                    FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.0001, captured_at=post_close),
                ]
                if min_first
                else [
                    FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.0001, captured_at=post_close),
                    FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.0003, captured_at=in_play_low),
                ]
            )
            session.add_all(snaps)
            session.commit()
            adb = _AsyncSessionShim(session)

            # Listed path (enriched by _enrich_with_schedule)
            listed = {
                "key": "test_open",
                "name": "Test Open",
                "champion": "Champ One",
                "commence_time": start.isoformat(),
                "resolution_date": actual_close.isoformat(),
            }
            golf_route._enrich_with_schedule(
                [listed],
                {
                    "test_open": {
                        "start_date": "2026-07-16",
                        "end_date": sched_end,
                        "status": "completed",
                        "champion": "Champ One",
                    }
                },
            )
            listed["champion"] = "Champ One"
            _, listed_low = await golf_route._load_golf_expectation_context(
                tournament=listed,
                live_state="settled",
                live_meta={},
                winner_market_ids=[10],
                db=adb,
            )

            # Reopened completed-tournament fallback path (uses _build_completed_tournament)
            class _CompletedDbShim:
                def __init__(self, real_adb):
                    self._real = real_adb
                    self._call = 0

                async def execute(self, stmt, *args, **kwargs):
                    self._call += 1
                    if self._call == 1:
                        return _AsyncResultWrapper(
                            SimpleNamespace(all=lambda: [market_row])
                        )
                    if self._call == 2:
                        return _AsyncResultWrapper(
                            SimpleNamespace(
                                scalars=lambda: SimpleNamespace(
                                    unique=lambda: SimpleNamespace(all=lambda: [market_row])
                                )
                            )
                        )
                    return await self._real.execute(stmt, *args, **kwargs)

            reopened = await golf_route._build_completed_tournament(
                "test-open",
                _CompletedDbShim(adb),
                golf_data={
                    "pga_schedule": [
                        {
                            "name": "Test Open",
                            "key": "test_open",
                            "start_date": "2026-07-16",
                            "end_date": sched_end,
                            "status": "completed",
                        }
                    ]
                },
            )
            assert reopened is not None
            assert reopened["resolution_date"] == sched_end
            assert reopened["actual_resolution_date"] == actual_close.isoformat()
            reopened["champion"] = reopened.get("champion") or "Champ One"
            _, reopened_low = await golf_route._load_golf_expectation_context(
                tournament=reopened,
                live_state="settled",
                live_meta={},
                winner_market_ids=[10],
                db=adb,
            )
            assert listed_low == pytest.approx(0.0003)
            assert reopened_low == pytest.approx(0.0003)
            assert listed_low == reopened_low
            session.close()


@pytest.mark.asyncio
async def test_verified_settled_at_bounds_post_settlement_readings_before_scheduled_close():
    """Checker #8184744795 & Coordinator #8184816369:
    3% (10 AM PT) -> 95% (2:48 PM PT) -> 100% (3 PM PT settled_at, api_settlement)
    -> 1% (4 PM PT) with resolution_date = 7 PM PT.
    Both listed and reopened views must exclude the 4 PM PT post-settlement reading
    and report 3% across later/date-only/missing schedule, both date formats, and
    both insertion orders. Unknown settled_at (None) retains existing behavior.
    """
    from types import SimpleNamespace

    start = _REAL_DATETIME(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc)
    morning_low = _REAL_DATETIME(2026, 7, 19, 17, 0, 0, tzinfo=timezone.utc)   # 10:00 AM PT -> 3%
    late_lead = _REAL_DATETIME(2026, 7, 19, 21, 48, 0, tzinfo=timezone.utc)    # 2:48 PM PT  -> 95%
    settled_ts = _REAL_DATETIME(2026, 7, 19, 22, 0, 0, tzinfo=timezone.utc)    # 3:00 PM PT  -> 100% (settled_at)
    post_settle = _REAL_DATETIME(2026, 7, 19, 23, 0, 0, tzinfo=timezone.utc)   # 4:00 PM PT  -> 1% (MUST IGNORE)
    sched_close = _REAL_DATETIME(2026, 7, 20, 2, 0, 0, tzinfo=timezone.utc)    # 7:00 PM PT  -> resolution_date

    schedule_cases = [
        ("2026-07-19", True),
        ("2026-07-19T00:00:00+00:00", True),
        ("2026-07-20T02:00:00+00:00", True),
        (None, True),
    ]

    for sched_end, has_settled_at in [*schedule_cases, ("2026-07-19T00:00:00+00:00", False)]:
        for min_first in (True, False):
            _engine, session = _create_sqlite_session()
            eff_settled = settled_ts if has_settled_at else None
            session.execute(
                text(
                    "INSERT INTO futures_markets (id, source, external_id, name, market_type, mutually_exclusive, status, commence_time, resolution_date, settled_at) "
                    "VALUES (10, 'kalshi', 'KXPGATOUR-TESTOPEN26', 'Test Open Winner', 'field', 1, 'resolved', :ct, :rd, :sa)"
                ),
                {"ct": start, "rd": sched_close, "sa": eff_settled},
            )
            session.add_all(
                [
                    FuturesOutcome(
                        id=1,
                        market_id=10,
                        external_id="dg:1",
                        name="Champ One",
                        opening_probability=0.12,
                        current_probability=1.0,
                        is_winner=True,
                        resolution_source="api_settlement",
                    ),
                    FuturesOutcome(
                        id=2,
                        market_id=10,
                        external_id="dg:2",
                        name="Runner Up",
                        opening_probability=0.18,
                        current_probability=0.0,
                        is_winner=False,
                        resolution_source="api_settlement",
                    ),
                ]
            )
            snaps = [
                FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.03, captured_at=morning_low),
                FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.95, captured_at=late_lead),
                FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=1.0, captured_at=settled_ts),
                FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.01, captured_at=post_settle),
            ]
            if not min_first:
                snaps = list(reversed(snaps))
            session.add_all(snaps)
            session.commit()
            adb = _AsyncSessionShim(session)

            market_row = SimpleNamespace(
                id=10,
                source="kalshi",
                external_id="KXPGATOUR-TESTOPEN26",
                name="Test Open Winner",
                market_type="field",
                mutually_exclusive=True,
                status="resolved",
                commence_time=start,
                resolution_date=sched_close,
                settled_at=eff_settled,
                market_metadata={},
                outcomes=[
                    SimpleNamespace(
                        id=1,
                        name="Champ One",
                        external_id="dg:1",
                        current_probability=1.0,
                        opening_probability=0.12,
                        is_winner=True,
                        resolution_source="api_settlement",
                        current_american_odds=None,
                    ),
                    SimpleNamespace(
                        id=2,
                        name="Runner Up",
                        external_id="dg:2",
                        current_probability=0.0,
                        opening_probability=0.18,
                        is_winner=False,
                        resolution_source="api_settlement",
                        current_american_odds=None,
                    ),
                ],
            )

            # Listed path: _build_graded_tournament + _enrich_with_schedule
            graded = golf_route._build_graded_tournament(
                "test_open",
                [market_row],
                {"start_date": "2026-07-16", "end_date": sched_end or "2026-07-19"},
            )
            assert graded is not None
            if has_settled_at:
                assert graded["settled_at"] == settled_ts.isoformat()
            else:
                assert "settled_at" not in graded
            if sched_end is not None:
                golf_route._enrich_with_schedule(
                    [graded],
                    {
                        "test_open": {
                            "start_date": "2026-07-16",
                            "end_date": sched_end,
                            "status": "completed",
                            "champion": "Champ One",
                        }
                    },
                )
            graded["champion"] = "Champ One"
            _, listed_low = await golf_route._load_golf_expectation_context(
                tournament=graded,
                live_state="settled",
                live_meta={},
                winner_market_ids=[10],
                db=adb,
            )

            # Reopened path: _build_completed_tournament
            class _CompletedDbShim:
                def __init__(self, real_adb):
                    self._real = real_adb
                    self._call = 0

                async def execute(self, stmt, *args, **kwargs):
                    self._call += 1
                    if self._call == 1:
                        return _AsyncResultWrapper(SimpleNamespace(all=lambda: [market_row]))
                    if self._call == 2:
                        return _AsyncResultWrapper(
                            SimpleNamespace(
                                scalars=lambda: SimpleNamespace(
                                    unique=lambda: SimpleNamespace(all=lambda: [market_row])
                                )
                            )
                        )
                    return await self._real.execute(stmt, *args, **kwargs)

            pga_sched = (
                [
                    {
                        "name": "Test Open",
                        "key": "test_open",
                        "start_date": "2026-07-16",
                        "end_date": sched_end,
                        "status": "completed",
                    }
                ]
                if sched_end is not None
                else []
            )
            reopened = await golf_route._build_completed_tournament(
                "test-open",
                _CompletedDbShim(adb),
                golf_data={"pga_schedule": pga_sched},
            )
            assert reopened is not None
            reopened["champion"] = reopened.get("champion") or "Champ One"
            _, reopened_low = await golf_route._load_golf_expectation_context(
                tournament=reopened,
                live_state="settled",
                live_meta={},
                winner_market_ids=[10],
                db=adb,
            )

            if sched_end is None:
                # Missing schedule and no recorded first-play instant: withhold Lowest Live Win %.
                assert listed_low is None
                assert reopened_low is None
            elif has_settled_at:
                assert listed_low == pytest.approx(0.03)
                assert reopened_low == pytest.approx(0.03)
            else:
                # Unknown-time control keeps existing schedule-bounded behavior.
                assert listed_low == pytest.approx(0.01)
                assert reopened_low == pytest.approx(0.01)
            session.close()


@pytest.mark.asyncio
async def test_expectation_context_uses_play_start_not_market_close_or_listing_commence_time():
    """Checker #8185483160:
    For July 16-19 play with settled_at = July 19 3 PM PT and resolution_date = July 19 7 PM PT:
    - July 13 5 AM PT: 0.5%
    - July 15 9 AM PT: 12%
    - July 19 10 AM PT: 3%, 2:48 PM PT: 95%, 3 PM PT: 100%, 4 PM PT: 1%
    Whether commence_time is July 19 7 PM PT (close), July 12 5 AM PT (listing), or
    July 16 5 AM PT (actual tee-off), both input orders and both schedule date formats
    must yield 12% pre-tournament and 3% live low.
    """
    from types import SimpleNamespace

    pre_early = _REAL_DATETIME(2026, 7, 13, 12, 0, 0, tzinfo=timezone.utc)    # July 13 5 AM PT  -> 0.5%
    pre_last = _REAL_DATETIME(2026, 7, 15, 16, 0, 0, tzinfo=timezone.utc)     # July 15 9 AM PT  -> 12%
    morning_low = _REAL_DATETIME(2026, 7, 19, 17, 0, 0, tzinfo=timezone.utc)  # July 19 10 AM PT -> 3%
    late_lead = _REAL_DATETIME(2026, 7, 19, 21, 48, 0, tzinfo=timezone.utc)   # July 19 2:48 PM PT -> 95%
    settled_ts = _REAL_DATETIME(2026, 7, 19, 22, 0, 0, tzinfo=timezone.utc)   # July 19 3 PM PT  -> 100%
    post_settle = _REAL_DATETIME(2026, 7, 19, 23, 0, 0, tzinfo=timezone.utc)  # July 19 4 PM PT  -> 1%
    sched_close = _REAL_DATETIME(2026, 7, 20, 2, 0, 0, tzinfo=timezone.utc)   # July 19 7 PM PT

    commence_cases = [
        sched_close,                                                            # close-time bug
        _REAL_DATETIME(2026, 7, 12, 12, 0, 0, tzinfo=timezone.utc),            # listing date (July 12 5 AM PT)
        _REAL_DATETIME(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc),            # actual start (July 16 5 AM PT)
    ]

    for comm_dt in commence_cases:
        for sched_end in ("2026-07-19", "2026-07-19T00:00:00+00:00"):
            for min_first in (True, False):
                _engine, session = _create_sqlite_session()
                session.execute(
                    text(
                        "INSERT INTO futures_markets (id, source, external_id, name, market_type, mutually_exclusive, status, commence_time, resolution_date, settled_at) "
                        "VALUES (10, 'kalshi', 'KXPGATOUR-TESTOPEN26', 'Test Open Winner', 'field', 1, 'resolved', :ct, :rd, :sa)"
                    ),
                    {"ct": comm_dt, "rd": sched_close, "sa": settled_ts},
                )
                session.add_all(
                    [
                        FuturesOutcome(
                            id=1,
                            market_id=10,
                            external_id="dg:1",
                            name="Champ One",
                            opening_probability=0.08,
                            current_probability=1.0,
                            is_winner=True,
                            resolution_source="api_settlement",
                        ),
                        FuturesOutcome(
                            id=2,
                            market_id=10,
                            external_id="dg:2",
                            name="Runner Up",
                            opening_probability=0.18,
                            current_probability=0.0,
                            is_winner=False,
                            resolution_source="api_settlement",
                        ),
                    ]
                )
                snaps = [
                    FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.005, captured_at=pre_early),
                    FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.12, captured_at=pre_last),
                    FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.03, captured_at=morning_low),
                    FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.95, captured_at=late_lead),
                    FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=1.0, captured_at=settled_ts),
                    FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.01, captured_at=post_settle),
                ]
                if not min_first:
                    snaps = list(reversed(snaps))
                session.add_all(snaps)
                session.commit()
                adb = _AsyncSessionShim(session)

                market_row = SimpleNamespace(
                    id=10,
                    source="kalshi",
                    external_id="KXPGATOUR-TESTOPEN26",
                    name="Test Open Winner",
                    market_type="field",
                    mutually_exclusive=True,
                    status="resolved",
                    commence_time=comm_dt,
                    resolution_date=sched_close,
                    settled_at=settled_ts,
                    market_metadata={},
                    outcomes=[
                        SimpleNamespace(
                            id=1,
                            name="Champ One",
                            external_id="dg:1",
                            current_probability=1.0,
                            opening_probability=0.08,
                            is_winner=True,
                            resolution_source="api_settlement",
                            current_american_odds=None,
                        ),
                        SimpleNamespace(
                            id=2,
                            name="Runner Up",
                            external_id="dg:2",
                            current_probability=0.0,
                            opening_probability=0.18,
                            is_winner=False,
                            resolution_source="api_settlement",
                            current_american_odds=None,
                        ),
                    ],
                )

                # Listed view
                graded = golf_route._build_graded_tournament(
                    "test_open",
                    [market_row],
                    {"start_date": "2026-07-16", "end_date": sched_end},
                )
                assert graded is not None
                golf_route._enrich_with_schedule(
                    [graded],
                    {
                        "test_open": {
                            "start_date": "2026-07-16",
                            "end_date": sched_end,
                            "status": "completed",
                            "champion": "Champ One",
                        }
                    },
                )
                graded["champion"] = "Champ One"
                listed_base, listed_low = await golf_route._load_golf_expectation_context(
                    tournament=graded,
                    live_state="settled",
                    live_meta={},
                    winner_market_ids=[10],
                    db=adb,
                )
                assert listed_base["champ one"] == pytest.approx(0.12)
                if comm_dt.date() == _REAL_DATETIME(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc).date():
                    assert listed_low == pytest.approx(0.03)
                else:
                    # Only a date-only cutoff exists; actual play start cannot be established.
                    assert listed_low is None

                # Reopened view
                class _CompletedDbShim:
                    def __init__(self, real_adb):
                        self._real = real_adb
                        self._call = 0

                    async def execute(self, stmt, *args, **kwargs):
                        self._call += 1
                        if self._call == 1:
                            return _AsyncResultWrapper(SimpleNamespace(all=lambda: [market_row]))
                        if self._call == 2:
                            return _AsyncResultWrapper(
                                SimpleNamespace(
                                    scalars=lambda: SimpleNamespace(
                                        unique=lambda: SimpleNamespace(all=lambda: [market_row])
                                    )
                                )
                            )
                        return await self._real.execute(stmt, *args, **kwargs)

                reopened = await golf_route._build_completed_tournament(
                    "test-open",
                    _CompletedDbShim(adb),
                    golf_data={
                        "pga_schedule": [
                            {
                                "name": "Test Open",
                                "key": "test_open",
                                "start_date": "2026-07-16",
                                "end_date": sched_end,
                                "status": "completed",
                            }
                        ]
                    },
                )
                assert reopened is not None
                reopened["champion"] = reopened.get("champion") or "Champ One"
                reopened_base, reopened_low = await golf_route._load_golf_expectation_context(
                    tournament=reopened,
                    live_state="settled",
                    live_meta={},
                    winner_market_ids=[10],
                    db=adb,
                )
                assert reopened_base["champ one"] == pytest.approx(0.12)
                if comm_dt.date() == _REAL_DATETIME(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc).date():
                    assert reopened_low == pytest.approx(0.03)
                else:
                    assert reopened_low is None
                session.close()


@pytest.mark.asyncio
async def test_completed_fallback_preserves_recorded_first_tee_pregame_as_of(monkeypatch):
    """Checker #8188294973:
    July 16-19 play with recorded first tee at 5 AM PT July 16 (pregame_as_of = 12:00 UTC):
    - July 13 5 AM PT: 0.5%
    - July 15 9 AM PT: 12%
    - July 16 3 AM PT: 1%  (before first tee!)
    - July 16 4 AM PT: 14% (latest before first tee!)
    - July 19 10 AM PT: 3%, 2:48 PM PT: 95%, 3 PM PT: 100% settled_at, 4 PM PT: 1%
    Both listed and reopened (_build_completed_tournament) recaps must keep pregame_as_of
    and report 14% pre-tournament and 3% lowest live across both market clocks, both
    reading orders, both schedule formats, and supplied vs recovered settlement time.
    """
    from types import SimpleNamespace

    pre_early = _REAL_DATETIME(2026, 7, 13, 12, 0, 0, tzinfo=timezone.utc)    # July 13 5 AM PT -> 0.5%
    pre_prev = _REAL_DATETIME(2026, 7, 15, 16, 0, 0, tzinfo=timezone.utc)     # July 15 9 AM PT -> 12%
    pre_3am = _REAL_DATETIME(2026, 7, 16, 10, 0, 0, tzinfo=timezone.utc)      # July 16 3 AM PT -> 1%
    pre_4am = _REAL_DATETIME(2026, 7, 16, 11, 0, 0, tzinfo=timezone.utc)      # July 16 4 AM PT -> 14%
    first_tee = _REAL_DATETIME(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc)    # July 16 5 AM PT (pregame_as_of)
    morning_low = _REAL_DATETIME(2026, 7, 19, 17, 0, 0, tzinfo=timezone.utc)  # July 19 10 AM PT -> 3%
    late_lead = _REAL_DATETIME(2026, 7, 19, 21, 48, 0, tzinfo=timezone.utc)   # July 19 2:48 PM PT -> 95%
    settled_ts = _REAL_DATETIME(2026, 7, 19, 22, 0, 0, tzinfo=timezone.utc)   # July 19 3 PM PT -> 100%
    post_settle = _REAL_DATETIME(2026, 7, 19, 23, 0, 0, tzinfo=timezone.utc)  # July 19 4 PM PT -> 1%
    sched_close = _REAL_DATETIME(2026, 7, 20, 2, 0, 0, tzinfo=timezone.utc)   # July 19 7 PM PT
    listing_dt = _REAL_DATETIME(2026, 7, 12, 12, 0, 0, tzinfo=timezone.utc)   # July 12 5 AM PT

    # Simulate the first-play store consulted by _attach_pregame.
    def _fake_pregame_cutoff(_tourn, _markets, _redis):
        return first_tee, "recorded_first_tee"

    monkeypatch.setattr(golf_route, "_pregame_cutoff", _fake_pregame_cutoff)

    for comm_dt in (listing_dt, sched_close):
        for sched_end in ("2026-07-19", "2026-07-19T00:00:00+00:00"):
            for min_first in (True, False):
                for recover_settled in (False, True):
                    _engine, session = _create_sqlite_session()
                    session.execute(
                        text(
                            "INSERT INTO futures_markets (id, source, external_id, name, market_type, mutually_exclusive, status, commence_time, resolution_date, settled_at) "
                            "VALUES (10, 'kalshi', 'KXPGATOUR-TESTOPEN26', 'Test Open Winner', 'field', 1, 'resolved', :ct, :rd, :sa)"
                        ),
                        {"ct": comm_dt, "rd": sched_close, "sa": settled_ts},
                    )
                    session.add_all(
                        [
                            FuturesOutcome(
                                id=1,
                                market_id=10,
                                external_id="dg:1",
                                name="Champ One",
                                opening_probability=0.08,
                                current_probability=1.0,
                                is_winner=True,
                                resolution_source="api_settlement",
                            ),
                            FuturesOutcome(
                                id=2,
                                market_id=10,
                                external_id="dg:2",
                                name="Runner Up",
                                opening_probability=0.18,
                                current_probability=0.0,
                                is_winner=False,
                                resolution_source="api_settlement",
                            ),
                        ]
                    )
                    snaps = [
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.005, captured_at=pre_early),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.12, captured_at=pre_prev),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.01, captured_at=pre_3am),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.14, captured_at=pre_4am),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.03, captured_at=morning_low),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.95, captured_at=late_lead),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=1.0, captured_at=settled_ts),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.01, captured_at=post_settle),
                    ]
                    if not min_first:
                        snaps = list(reversed(snaps))
                    session.add_all(snaps)
                    session.commit()
                    adb = _AsyncSessionShim(session)

                    market_row = SimpleNamespace(
                        id=10,
                        source="kalshi",
                        external_id="KXPGATOUR-TESTOPEN26",
                        name="Test Open Winner",
                        market_type="field",
                        mutually_exclusive=True,
                        status="resolved",
                        commence_time=comm_dt,
                        resolution_date=sched_close,
                        settled_at=settled_ts,
                        market_metadata={},
                        outcomes=[
                            SimpleNamespace(
                                id=1,
                                name="Champ One",
                                external_id="dg:1",
                                current_probability=1.0,
                                opening_probability=0.08,
                                is_winner=True,
                                resolution_source="api_settlement",
                                current_american_odds=None,
                            ),
                            SimpleNamespace(
                                id=2,
                                name="Runner Up",
                                external_id="dg:2",
                                current_probability=0.0,
                                opening_probability=0.18,
                                is_winner=False,
                                resolution_source="api_settlement",
                                current_american_odds=None,
                            ),
                        ],
                    )

                    # Listed view attaches pregame_as_of
                    listed = golf_route._build_graded_tournament(
                        "test_open",
                        [market_row],
                        {"start_date": "2026-07-16", "end_date": sched_end},
                    )
                    assert listed is not None
                    golf_route._enrich_with_schedule(
                        [listed],
                        {
                            "test_open": {
                                "start_date": "2026-07-16",
                                "end_date": sched_end,
                                "status": "completed",
                                "champion": "Champ One",
                            }
                        },
                    )
                    listed["champion"] = "Champ One"
                    # SQLite adapter for _attach_pregame's Postgres LATERAL query.
                    class _PregameDbShim:
                        def __init__(self, real_adb, sync_sess):
                            self._real = real_adb
                            self._sess = sync_sess

                        async def execute(self, stmt, params=None, *args, **kwargs):
                            if stmt is golf_route._PREGAME_AS_OF_SQL:
                                out_rows = []
                                for oid in params["outcome_ids"]:
                                    row = self._sess.execute(
                                        text(
                                            "SELECT outcome_id, probability, yes_bid, yes_ask "
                                            "FROM futures_odds_snapshots "
                                            "WHERE outcome_id = :oid AND captured_at < :cutoff "
                                            "AND COALESCE(valid_until, captured_at) >= :floor "
                                            "ORDER BY captured_at DESC LIMIT 1"
                                        ),
                                        {"oid": oid, "cutoff": params["cutoff"], "floor": params["floor"]},
                                    ).first()
                                    if row is not None:
                                        out_rows.append(
                                            SimpleNamespace(
                                                outcome_id=row[0],
                                                probability=row[1],
                                                yes_bid=row[2],
                                                yes_ask=row[3],
                                            )
                                        )
                                return out_rows
                            return await self._real.execute(stmt, params, *args, **kwargs)

                    pregame_db = _PregameDbShim(adb, session)
                    await golf_route._attach_pregame(
                        pregame_db, [listed], {"test_open": [market_row]}, _REAL_DATETIME(2026, 7, 19, 23, 45, 0, tzinfo=timezone.utc)
                    )
                    assert listed["pregame_as_of"] == first_tee.isoformat()
                    if recover_settled:
                        listed.pop("settled_at", None)
                    listed_base, listed_low = await golf_route._load_golf_expectation_context(
                        tournament=listed,
                        live_state="settled",
                        live_meta={},
                        winner_market_ids=[10],
                        db=adb,
                    )
                    assert listed_base["champ one"] == pytest.approx(0.14)
                    assert listed_low == pytest.approx(0.03)

                    # Reopened completed fallback must also preserve pregame_as_of
                    class _CompletedDbShim:
                        def __init__(self, real_pg_db):
                            self._real = real_pg_db
                            self._call = 0

                        async def execute(self, stmt, *args, **kwargs):
                            self._call += 1
                            if self._call == 1:
                                return _AsyncResultWrapper(SimpleNamespace(all=lambda: [market_row]))
                            if self._call == 2:
                                return _AsyncResultWrapper(
                                    SimpleNamespace(
                                        scalars=lambda: SimpleNamespace(
                                            unique=lambda: SimpleNamespace(all=lambda: [market_row])
                                        )
                                    )
                                )
                            return await self._real.execute(stmt, *args, **kwargs)

                    reopened = await golf_route._build_completed_tournament(
                        "test-open",
                        _CompletedDbShim(pregame_db),
                        golf_data={
                            "pga_schedule": [
                                {
                                    "name": "Test Open",
                                    "key": "test_open",
                                    "start_date": "2026-07-16",
                                    "end_date": sched_end,
                                    "status": "completed",
                                }
                            ]
                        },
                    )
                    assert reopened is not None
                    assert reopened["pregame_as_of"] == first_tee.isoformat()
                    reopened["champion"] = reopened.get("champion") or "Champ One"
                    if recover_settled:
                        reopened.pop("settled_at", None)
                    reopened_base, reopened_low = await golf_route._load_golf_expectation_context(
                        tournament=reopened,
                        live_state="settled",
                        live_meta={},
                        winner_market_ids=[10],
                        db=adb,
                    )
                    assert reopened_base["champ one"] == pytest.approx(0.14)
                    assert reopened_low == pytest.approx(0.03)
                    session.close()


@pytest.mark.asyncio
async def test_absent_first_play_store_keeps_pregame_fallback_separate_from_live_low(monkeypatch):
    """Checker #8188802635 / Coordinator #8192160724:
    When the first-play store is absent, `_attach_pregame` writes the documented
    midnight-UTC date fallback (5 PM PT July 15, basis='start_date') into pregame_as_of.
    - Case A (commence_time = July 16 5 AM PT, same-day non-midnight):
      July 15 readings (12% 9 AM, 1% 7 PM, 14% 9 PM) must NOT leak into Lowest Live Win %;
      both listed and reopened report 12% pre-tournament and 3% live low.
    - Case B (no play-start instant — commence_time = July 19 7 PM PT or July 12 5 AM PT):
      keep 12% Pregame fallback and withhold Lowest Live Win % (None).
    """
    from types import SimpleNamespace

    pre_9am = _REAL_DATETIME(2026, 7, 15, 16, 0, 0, tzinfo=timezone.utc)      # July 15 9 AM PT -> 12%
    pre_7pm = _REAL_DATETIME(2026, 7, 16, 2, 0, 0, tzinfo=timezone.utc)       # July 15 7 PM PT -> 1% (MUST NOT BE LIVE LOW)
    pre_9pm = _REAL_DATETIME(2026, 7, 16, 4, 0, 0, tzinfo=timezone.utc)       # July 15 9 PM PT -> 14%
    live_10am = _REAL_DATETIME(2026, 7, 19, 17, 0, 0, tzinfo=timezone.utc)    # July 19 10 AM PT -> 3%
    live_248pm = _REAL_DATETIME(2026, 7, 19, 21, 48, 0, tzinfo=timezone.utc)  # July 19 2:48 PM PT -> 95%
    settled_ts = _REAL_DATETIME(2026, 7, 19, 22, 0, 0, tzinfo=timezone.utc)   # July 19 3 PM PT -> 100%
    post_4pm = _REAL_DATETIME(2026, 7, 19, 23, 0, 0, tzinfo=timezone.utc)     # July 19 4 PM PT -> 1%
    date_fallback = _REAL_DATETIME(2026, 7, 16, 0, 0, 0, tzinfo=timezone.utc) # 5 PM PT July 15 (midnight UTC)

    actual_start = _REAL_DATETIME(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc) # July 16 5 AM PT
    sched_close = _REAL_DATETIME(2026, 7, 20, 2, 0, 0, tzinfo=timezone.utc)  # July 19 7 PM PT
    listing_dt = _REAL_DATETIME(2026, 7, 12, 12, 0, 0, tzinfo=timezone.utc)   # July 12 5 AM PT

    def _fake_fallback_cutoff(_tourn, _markets, _redis):
        return date_fallback, "start_date"

    monkeypatch.setattr(golf_route, "_pregame_cutoff", _fake_fallback_cutoff)

    # Case A: actual same-day commence_time across both orders, both schedule formats, supplied/recovered settled_at
    for comm_dt, expect_low in ((actual_start, 0.03), (sched_close, None), (listing_dt, None)):
        for sched_end in ("2026-07-19", "2026-07-19T00:00:00+00:00"):
            for min_first in (True, False):
                for recover_settled in (False, True):
                    _engine, session = _create_sqlite_session()
                    session.execute(
                        text(
                            "INSERT INTO futures_markets (id, source, external_id, name, market_type, mutually_exclusive, status, commence_time, resolution_date, settled_at) "
                            "VALUES (10, 'kalshi', 'KXPGATOUR-TESTOPEN26', 'Test Open Winner', 'field', 1, 'resolved', :ct, :rd, :sa)"
                        ),
                        {"ct": comm_dt, "rd": sched_close, "sa": settled_ts},
                    )
                    session.add_all(
                        [
                            FuturesOutcome(
                                id=1, market_id=10, external_id="dg:1", name="Champ One",
                                opening_probability=0.08, current_probability=1.0,
                                is_winner=True, resolution_source="api_settlement",
                            ),
                            FuturesOutcome(
                                id=2, market_id=10, external_id="dg:2", name="Runner Up",
                                opening_probability=0.18, current_probability=0.0,
                                is_winner=False, resolution_source="api_settlement",
                            ),
                        ]
                    )
                    snaps = [
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.12, captured_at=pre_9am),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.01, captured_at=pre_7pm),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.14, captured_at=pre_9pm),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.03, captured_at=live_10am),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.95, captured_at=live_248pm),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=1.0, captured_at=settled_ts),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.01, captured_at=post_4pm),
                    ]
                    if not min_first:
                        snaps = list(reversed(snaps))
                    session.add_all(snaps)
                    session.commit()
                    adb = _AsyncSessionShim(session)

                    market_row = SimpleNamespace(
                        id=10, source="kalshi", external_id="KXPGATOUR-TESTOPEN26",
                        name="Test Open Winner", market_type="field", mutually_exclusive=True,
                        status="resolved", commence_time=comm_dt, resolution_date=sched_close,
                        settled_at=settled_ts, market_metadata={},
                        outcomes=[
                            SimpleNamespace(
                                id=1, name="Champ One", external_id="dg:1", current_probability=1.0,
                                opening_probability=0.08, is_winner=True,
                                resolution_source="api_settlement", current_american_odds=None,
                            ),
                            SimpleNamespace(
                                id=2, name="Runner Up", external_id="dg:2", current_probability=0.0,
                                opening_probability=0.18, is_winner=False,
                                resolution_source="api_settlement", current_american_odds=None,
                            ),
                        ],
                    )

                    class _PregameDbShim:
                        def __init__(self, real_adb, sync_sess):
                            self._real = real_adb
                            self._sess = sync_sess

                        async def execute(self, stmt, params=None, *args, **kwargs):
                            if stmt is golf_route._PREGAME_AS_OF_SQL:
                                out_rows = []
                                for oid in params["outcome_ids"]:
                                    row = self._sess.execute(
                                        text(
                                            "SELECT outcome_id, probability, yes_bid, yes_ask "
                                            "FROM futures_odds_snapshots "
                                            "WHERE outcome_id = :oid AND captured_at < :cutoff "
                                            "AND COALESCE(valid_until, captured_at) >= :floor "
                                            "ORDER BY captured_at DESC LIMIT 1"
                                        ),
                                        {"oid": oid, "cutoff": params["cutoff"], "floor": params["floor"]},
                                    ).first()
                                    if row is not None:
                                        out_rows.append(
                                            SimpleNamespace(
                                                outcome_id=row[0], probability=row[1],
                                                yes_bid=row[2], yes_ask=row[3],
                                            )
                                        )
                                return out_rows
                            return await self._real.execute(stmt, params, *args, **kwargs)

                    pregame_db = _PregameDbShim(adb, session)

                    listed = golf_route._build_graded_tournament(
                        "test_open", [market_row],
                        {"start_date": "2026-07-16", "end_date": sched_end},
                    )
                    assert listed is not None
                    golf_route._enrich_with_schedule(
                        [listed],
                        {"test_open": {"start_date": "2026-07-16", "end_date": sched_end, "status": "completed", "champion": "Champ One"}},
                    )
                    listed["champion"] = "Champ One"
                    await golf_route._attach_pregame(
                        pregame_db, [listed], {"test_open": [market_row]},
                        _REAL_DATETIME(2026, 7, 19, 23, 45, 0, tzinfo=timezone.utc),
                    )
                    assert listed["pregame_as_of"] == date_fallback.isoformat()
                    assert listed["pregame_cutoff_basis"] == "start_date"
                    if recover_settled:
                        listed.pop("settled_at", None)
                    listed_base, listed_low = await golf_route._load_golf_expectation_context(
                        tournament=listed, live_state="settled", live_meta={},
                        winner_market_ids=[10], db=adb,
                    )
                    assert listed_base["champ one"] == pytest.approx(0.12)
                    if expect_low is None:
                        assert listed_low is None
                    else:
                        assert listed_low == pytest.approx(expect_low)

                    class _CompletedDbShim:
                        def __init__(self, real_pg_db):
                            self._real = real_pg_db
                            self._call = 0

                        async def execute(self, stmt, *args, **kwargs):
                            self._call += 1
                            if self._call == 1:
                                return _AsyncResultWrapper(SimpleNamespace(all=lambda: [market_row]))
                            if self._call == 2:
                                return _AsyncResultWrapper(
                                    SimpleNamespace(
                                        scalars=lambda: SimpleNamespace(
                                            unique=lambda: SimpleNamespace(all=lambda: [market_row])
                                        )
                                    )
                                )
                            return await self._real.execute(stmt, *args, **kwargs)

                    reopened = await golf_route._build_completed_tournament(
                        "test-open",
                        _CompletedDbShim(pregame_db),
                        golf_data={"pga_schedule": [{"name": "Test Open", "key": "test_open", "start_date": "2026-07-16", "end_date": sched_end, "status": "completed"}]},
                    )
                    assert reopened is not None
                    assert reopened["pregame_as_of"] == date_fallback.isoformat()
                    assert reopened["pregame_cutoff_basis"] == "start_date"
                    reopened["champion"] = reopened.get("champion") or "Champ One"
                    if recover_settled:
                        reopened.pop("settled_at", None)
                    reopened_base, reopened_low = await golf_route._load_golf_expectation_context(
                        tournament=reopened, live_state="settled", live_meta={},
                        winner_market_ids=[10], db=adb,
                    )
                    assert reopened_base["champ one"] == pytest.approx(0.12)
                    if expect_low is None:
                        assert reopened_low is None
                    else:
                        assert reopened_low == pytest.approx(expect_low)
                    session.close()


@pytest.mark.asyncio
async def test_no_schedule_or_next_season_only_withholds_snapshot_pregame_and_live_low(monkeypatch):
    """Checker #8198598144:
    When a completed tournament is reopened with NO matching schedule (empty or only
    the 2027 edition) and no recorded first-play instant, raw market commence_time
    (listing time July 12 5 AM PT or close time July 19 7 PM PT) must NOT be treated
    as play start: snapshot Pregame is withheld (falling back to opening_probability
    8%) and Lowest Live Win % is withheld (None).
    """
    from types import SimpleNamespace

    pre_early = _REAL_DATETIME(2026, 7, 13, 12, 0, 0, tzinfo=timezone.utc)    # July 13 5 AM PT -> 0.5%
    pre_9am = _REAL_DATETIME(2026, 7, 15, 16, 0, 0, tzinfo=timezone.utc)      # July 15 9 AM PT -> 12%
    pre_7pm = _REAL_DATETIME(2026, 7, 16, 2, 0, 0, tzinfo=timezone.utc)       # July 15 7 PM PT -> 1%
    pre_9pm = _REAL_DATETIME(2026, 7, 16, 4, 0, 0, tzinfo=timezone.utc)       # July 15 9 PM PT -> 14%
    live_10am = _REAL_DATETIME(2026, 7, 19, 17, 0, 0, tzinfo=timezone.utc)    # July 19 10 AM PT -> 3%
    live_2pm = _REAL_DATETIME(2026, 7, 19, 21, 0, 0, tzinfo=timezone.utc)     # July 19 2 PM PT -> 95%
    settled_ts = _REAL_DATETIME(2026, 7, 19, 22, 0, 0, tzinfo=timezone.utc)   # July 19 3 PM PT -> 100%
    sched_close = _REAL_DATETIME(2026, 7, 20, 2, 0, 0, tzinfo=timezone.utc)   # July 19 7 PM PT
    listing_dt = _REAL_DATETIME(2026, 7, 12, 12, 0, 0, tzinfo=timezone.utc)   # July 12 5 AM PT

    def _no_first_play(_tourn, _markets, _redis):
        return None, None

    monkeypatch.setattr(golf_route, "_pregame_cutoff", _no_first_play)

    schedules = [
        [],
        [
            {
                "name": "Test Open",
                "key": "test_open",
                "start_date": "2027-07-15",
                "end_date": "2027-07-18",
                "status": "upcoming",
            }
        ],
    ]

    for pga_schedule in schedules:
        for comm_dt in (listing_dt, sched_close):
            for min_first in (True, False):
                for recover_settled in (False, True):
                    _engine, session = _create_sqlite_session()
                    session.execute(
                        text(
                            "INSERT INTO futures_markets (id, source, external_id, name, market_type, mutually_exclusive, status, commence_time, resolution_date, settled_at) "
                            "VALUES (10, 'kalshi', 'KXPGATOUR-TESTOPEN26', 'Test Open Winner', 'field', 1, 'resolved', :ct, :rd, :sa)"
                        ),
                        {"ct": comm_dt, "rd": sched_close, "sa": settled_ts},
                    )
                    session.add_all(
                        [
                            FuturesOutcome(
                                id=1, market_id=10, external_id="dg:1", name="Champ One",
                                opening_probability=0.08, current_probability=1.0,
                                is_winner=True, resolution_source="api_settlement",
                            ),
                            FuturesOutcome(
                                id=2, market_id=10, external_id="dg:2", name="Runner Up",
                                opening_probability=0.18, current_probability=0.0,
                                is_winner=False, resolution_source="api_settlement",
                            ),
                        ]
                    )
                    snaps = [
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.005, captured_at=pre_early),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.12, captured_at=pre_9am),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.01, captured_at=pre_7pm),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.14, captured_at=pre_9pm),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.03, captured_at=live_10am),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.95, captured_at=live_2pm),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=1.0, captured_at=settled_ts),
                    ]
                    if not min_first:
                        snaps = list(reversed(snaps))
                    session.add_all(snaps)
                    session.commit()
                    adb = _AsyncSessionShim(session)

                    market_row = SimpleNamespace(
                        id=10, source="kalshi", external_id="KXPGATOUR-TESTOPEN26",
                        name="Test Open Winner", market_type="field", mutually_exclusive=True,
                        status="resolved", commence_time=comm_dt, resolution_date=sched_close,
                        settled_at=settled_ts, market_metadata={},
                        outcomes=[
                            SimpleNamespace(
                                id=1, name="Champ One", external_id="dg:1", current_probability=1.0,
                                opening_probability=0.08, is_winner=True,
                                resolution_source="api_settlement", current_american_odds=None,
                            ),
                            SimpleNamespace(
                                id=2, name="Runner Up", external_id="dg:2", current_probability=0.0,
                                opening_probability=0.18, is_winner=False,
                                resolution_source="api_settlement", current_american_odds=None,
                            ),
                        ],
                    )

                    class _CompletedDbShim:
                        def __init__(self, real_adb):
                            self._real = real_adb
                            self._call = 0

                        async def execute(self, stmt, *args, **kwargs):
                            self._call += 1
                            if self._call == 1:
                                return _AsyncResultWrapper(SimpleNamespace(all=lambda: [market_row]))
                            if self._call == 2:
                                return _AsyncResultWrapper(
                                    SimpleNamespace(
                                        scalars=lambda: SimpleNamespace(
                                            unique=lambda: SimpleNamespace(all=lambda: [market_row])
                                        )
                                    )
                                )
                            return await self._real.execute(stmt, *args, **kwargs)

                    reopened = await golf_route._build_completed_tournament(
                        "test-open",
                        _CompletedDbShim(adb),
                        golf_data={"pga_schedule": pga_schedule},
                    )
                    assert reopened is not None
                    assert reopened.get("start_date") is None
                    assert reopened.get("pregame_as_of") is None
                    reopened["champion"] = reopened.get("champion") or "Champ One"
                    if recover_settled:
                        reopened.pop("settled_at", None)
                    base, low = await golf_route._load_golf_expectation_context(
                        tournament=reopened, live_state="settled", live_meta={},
                        winner_market_ids=[10], db=adb,
                    )
                    assert base["champ one"] == pytest.approx(0.08)
                    assert low is None
                    session.close()


@pytest.mark.asyncio
async def test_recorded_start_preserved_when_first_reading_arrives_after_tee_off(monkeypatch):
    """#16939 / Checker #8199341460:
    Recorded start at 5 AM PT July 16 (first_play = 12:00 UTC), EMPTY pre-start
    series (first snapshot arrives at 6 AM PT July 16 at 2%), and market listing /
    closing clocks outside the start day. Both listed and reopened recaps must:
    - preserve pregame_as_of and pregame_cutoff_basis='first_play',
    - keep pregame baseline honestly withheld (blank, never fabricated),
    - still compute the valid 2% in-play low while excluding post-settlement 0.5%.
    Control: when pregame_cutoff returns (None, None) and schedule is missing,
    both pregame_as_of and in-play low stay withheld.
    """
    from types import SimpleNamespace

    first_tee = _REAL_DATETIME(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc)    # July 16 5 AM PT
    first_in_play = _REAL_DATETIME(2026, 7, 16, 13, 0, 0, tzinfo=timezone.utc) # July 16 6 AM PT -> 2%
    late_lead = _REAL_DATETIME(2026, 7, 19, 21, 48, 0, tzinfo=timezone.utc)    # July 19 2:48 PM PT -> 95%
    settled_ts = _REAL_DATETIME(2026, 7, 19, 22, 0, 0, tzinfo=timezone.utc)    # July 19 3 PM PT -> 100%
    post_settle = _REAL_DATETIME(2026, 7, 19, 23, 0, 0, tzinfo=timezone.utc)   # July 19 4 PM PT -> 0.5%
    sched_close = _REAL_DATETIME(2026, 7, 20, 2, 0, 0, tzinfo=timezone.utc)    # July 19 7 PM PT
    listing_dt = _REAL_DATETIME(2026, 7, 12, 12, 0, 0, tzinfo=timezone.utc)    # July 12 5 AM PT
    as_of_now = _REAL_DATETIME(2026, 7, 19, 23, 45, 0, tzinfo=timezone.utc)

    def _recorded_first_play(_tourn, _markets, _redis):
        return first_tee, "first_play"

    monkeypatch.setattr(golf_route, "_pregame_cutoff", _recorded_first_play)

    for comm_dt in (listing_dt, sched_close):
        for sched_end in ("2026-07-19", "2026-07-19T00:00:00+00:00"):
            for min_first in (True, False):
                for recover_settled in (False, True):
                    _engine, session = _create_sqlite_session()
                    session.execute(
                        text(
                            "INSERT INTO futures_markets (id, source, external_id, name, market_type, mutually_exclusive, status, commence_time, resolution_date, settled_at) "
                            "VALUES (10, 'kalshi', 'KXPGATOUR-TESTOPEN26', 'Test Open Winner', 'field', 1, 'resolved', :ct, :rd, :sa)"
                        ),
                        {"ct": comm_dt, "rd": sched_close, "sa": settled_ts},
                    )
                    session.add_all(
                        [
                            FuturesOutcome(
                                id=1,
                                market_id=10,
                                external_id="dg:1",
                                name="Champ One",
                                opening_probability=None,
                                current_probability=1.0,
                                is_winner=True,
                                resolution_source="api_settlement",
                            ),
                            FuturesOutcome(
                                id=2,
                                market_id=10,
                                external_id="dg:2",
                                name="Runner Up",
                                opening_probability=None,
                                current_probability=0.0,
                                is_winner=False,
                                resolution_source="api_settlement",
                            ),
                        ]
                    )
                    snaps = [
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.02, captured_at=first_in_play),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.95, captured_at=late_lead),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=1.0, captured_at=settled_ts),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.005, captured_at=post_settle),
                    ]
                    if not min_first:
                        snaps = list(reversed(snaps))
                    session.add_all(snaps)
                    session.commit()
                    adb = _AsyncSessionShim(session)

                    market_row = SimpleNamespace(
                        id=10,
                        source="kalshi",
                        external_id="KXPGATOUR-TESTOPEN26",
                        name="Test Open Winner",
                        status="resolved",
                        market_type="field",
                        mutually_exclusive=True,
                        commence_time=comm_dt,
                        resolution_date=sched_close,
                        settled_at=settled_ts,
                        market_metadata={},
                        outcomes=[
                            SimpleNamespace(
                                id=1, name="Champ One", external_id="dg:1", current_probability=1.0,
                                opening_probability=None, is_winner=True,
                                resolution_source="api_settlement", current_american_odds=None,
                            ),
                            SimpleNamespace(
                                id=2, name="Runner Up", external_id="dg:2", current_probability=0.0,
                                opening_probability=None, is_winner=False,
                                resolution_source="api_settlement", current_american_odds=None,
                            ),
                        ],
                    )
                    sched = {
                        "name": "Test Open",
                        "key": "test_open",
                        "start_date": "2026-07-16",
                        "end_date": sched_end,
                        "status": "completed",
                        "champion": "Champ One",
                    }
                    listed = golf_route._build_graded_tournament(
                        "test_open",
                        [market_row],
                        {"start_date": "2026-07-16", "end_date": sched_end},
                    )
                    assert listed is not None
                    golf_route._enrich_with_schedule([listed], {"test_open": sched})
                    listed["champion"] = "Champ One"

                    class _EmptyPregameDbShim:
                        def __init__(self, real_adb):
                            self._real = real_adb

                        async def execute(self, stmt, params=None, *args, **kwargs):
                            if "LATERAL" in str(stmt):
                                return []
                            return await self._real.execute(stmt, params, *args, **kwargs)

                    pg_db = _EmptyPregameDbShim(adb)
                    await golf_route._attach_pregame(pg_db, [listed], {"test_open": [market_row]}, as_of_now)
                    assert listed["pregame_as_of"] == first_tee.isoformat()
                    assert listed["pregame_cutoff_basis"] == "first_play"
                    if recover_settled:
                        listed.pop("settled_at", None)
                    listed_base, listed_low = await golf_route._load_golf_expectation_context(
                        tournament=listed, live_state="settled", live_meta={},
                        winner_market_ids=[10], db=adb,
                    )
                    assert "champ one" not in listed_base
                    assert listed_low == pytest.approx(0.02)

                    class _CompletedDbShim:
                        def __init__(self, real_pg_db):
                            self._real = real_pg_db
                            self._call = 0

                        async def execute(self, stmt, *args, **kwargs):
                            self._call += 1
                            if self._call == 1:
                                return _AsyncResultWrapper(SimpleNamespace(all=lambda: [market_row]))
                            if self._call == 2:
                                return _AsyncResultWrapper(
                                    SimpleNamespace(
                                        scalars=lambda: SimpleNamespace(
                                            unique=lambda: SimpleNamespace(all=lambda: [market_row])
                                        )
                                    )
                                )
                            return await self._real.execute(stmt, *args, **kwargs)

                    reopened = await golf_route._build_completed_tournament(
                        "test-open",
                        _CompletedDbShim(pg_db),
                        golf_data={"pga_schedule": [sched]},
                    )
                    assert reopened is not None
                    assert reopened["pregame_as_of"] == first_tee.isoformat()
                    assert reopened["pregame_cutoff_basis"] == "first_play"
                    reopened["champion"] = reopened.get("champion") or "Champ One"
                    if recover_settled:
                        reopened.pop("settled_at", None)
                    reopened_base, reopened_low = await golf_route._load_golf_expectation_context(
                        tournament=reopened, live_state="settled", live_meta={},
                        winner_market_ids=[10], db=adb,
                    )
                    assert "champ one" not in reopened_base
                    assert reopened_low == pytest.approx(0.02)
                    session.close()

    # Control: with no recorded start AND no matching schedule, both pregame and low stay withheld.
    monkeypatch.setattr(golf_route, "_pregame_cutoff", lambda _t, _m, _r: (None, None))
    _engine, session = _create_sqlite_session()
    session.execute(
        text(
            "INSERT INTO futures_markets (id, source, external_id, name, market_type, mutually_exclusive, status, commence_time, resolution_date, settled_at) "
            "VALUES (10, 'kalshi', 'KXPGATOUR-TESTOPEN26', 'Test Open Winner', 'field', 1, 'resolved', :ct, :rd, :sa)"
        ),
        {"ct": listing_dt, "rd": sched_close, "sa": settled_ts},
    )
    session.add(
        FuturesOutcome(
            id=1, market_id=10, external_id="dg:1", name="Champ One",
            opening_probability=None, current_probability=1.0,
            is_winner=True, resolution_source="api_settlement",
        )
    )
    session.add(FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.02, captured_at=first_in_play))
    session.commit()
    adb = _AsyncSessionShim(session)
    listed = {"key": "test_open", "champion": "Champ One", "commence_time": listing_dt.isoformat(), "settled_at": settled_ts.isoformat()}
    await golf_route._attach_pregame(adb, [listed], {"test_open": [SimpleNamespace(id=10, outcomes=[SimpleNamespace(id=1)])]}, as_of_now)
    assert listed["pregame_as_of"] is None
    assert listed["pregame_cutoff_basis"] is None
    ctrl_base, ctrl_low = await golf_route._load_golf_expectation_context(
        tournament=listed, live_state="settled", live_meta={}, winner_market_ids=[10], db=adb
    )
    assert "champ one" not in ctrl_base
    assert ctrl_low is None
    session.close()


@pytest.mark.asyncio
async def test_exact_start_reading_is_in_play_only_never_pregame(monkeypatch):
    """#16939 / Checker #8210061704:
    When the first reading lands at the EXACT recorded start timestamp (5 AM PT
    at 1%, followed by 2% at 6 AM, with an empty pre-start series and no opening
    probability), keep the exact-start reading strictly on the in-play side only
    (matching _PREGAME_AS_OF_SQL's strict `<`):
    - pre-tournament baseline stays honestly absent (never 1%, no false 99-pt rise),
    - lowest in-play win % records 1%,
    - post-settlement 0.5% stays excluded.
    """
    from types import SimpleNamespace

    first_tee = _REAL_DATETIME(2026, 7, 16, 12, 0, 0, tzinfo=timezone.utc)    # July 16 5 AM PT -> 1%
    second_live = _REAL_DATETIME(2026, 7, 16, 13, 0, 0, tzinfo=timezone.utc)  # July 16 6 AM PT -> 2%
    late_lead = _REAL_DATETIME(2026, 7, 19, 21, 48, 0, tzinfo=timezone.utc)   # July 19 2:48 PM PT -> 95%
    settled_ts = _REAL_DATETIME(2026, 7, 19, 22, 0, 0, tzinfo=timezone.utc)   # July 19 3 PM PT -> 100%
    post_settle = _REAL_DATETIME(2026, 7, 19, 23, 0, 0, tzinfo=timezone.utc)  # July 19 4 PM PT -> 0.5%
    sched_close = _REAL_DATETIME(2026, 7, 20, 2, 0, 0, tzinfo=timezone.utc)   # July 19 7 PM PT
    listing_dt = _REAL_DATETIME(2026, 7, 12, 12, 0, 0, tzinfo=timezone.utc)   # July 12 5 AM PT
    as_of_now = _REAL_DATETIME(2026, 7, 19, 23, 45, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(golf_route, "_pregame_cutoff", lambda _t, _m, _r: (first_tee, "first_play"))

    for comm_dt in (listing_dt, sched_close):
        for sched_end in ("2026-07-19", "2026-07-19T00:00:00+00:00"):
            for min_first in (True, False):
                for recover_settled in (False, True):
                    _engine, session = _create_sqlite_session()
                    session.execute(
                        text(
                            "INSERT INTO futures_markets (id, source, external_id, name, market_type, mutually_exclusive, status, commence_time, resolution_date, settled_at) "
                            "VALUES (10, 'kalshi', 'KXPGATOUR-TESTOPEN26', 'Test Open Winner', 'field', 1, 'resolved', :ct, :rd, :sa)"
                        ),
                        {"ct": comm_dt, "rd": sched_close, "sa": settled_ts},
                    )
                    session.add_all(
                        [
                            FuturesOutcome(
                                id=1, market_id=10, external_id="dg:1", name="Champ One",
                                opening_probability=None, current_probability=1.0,
                                is_winner=True, resolution_source="api_settlement",
                            ),
                            FuturesOutcome(
                                id=2, market_id=10, external_id="dg:2", name="Runner Up",
                                opening_probability=None, current_probability=0.0,
                                is_winner=False, resolution_source="api_settlement",
                            ),
                        ]
                    )
                    snaps = [
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.01, captured_at=first_tee),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.02, captured_at=second_live),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.95, captured_at=late_lead),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=1.0, captured_at=settled_ts),
                        FuturesOddsSnapshot(outcome_id=1, bookmaker="b", probability=0.005, captured_at=post_settle),
                    ]
                    if not min_first:
                        snaps = list(reversed(snaps))
                    session.add_all(snaps)
                    session.commit()
                    adb = _AsyncSessionShim(session)

                    market_row = SimpleNamespace(
                        id=10, source="kalshi", external_id="KXPGATOUR-TESTOPEN26",
                        name="Test Open Winner", status="resolved", market_type="field",
                        mutually_exclusive=True, commence_time=comm_dt,
                        resolution_date=sched_close, settled_at=settled_ts, market_metadata={},
                        outcomes=[
                            SimpleNamespace(
                                id=1, name="Champ One", external_id="dg:1", current_probability=1.0,
                                opening_probability=None, is_winner=True,
                                resolution_source="api_settlement", current_american_odds=None,
                            ),
                            SimpleNamespace(
                                id=2, name="Runner Up", external_id="dg:2", current_probability=0.0,
                                opening_probability=None, is_winner=False,
                                resolution_source="api_settlement", current_american_odds=None,
                            ),
                        ],
                    )
                    sched = {
                        "name": "Test Open", "key": "test_open",
                        "start_date": "2026-07-16", "end_date": sched_end,
                        "status": "completed", "champion": "Champ One",
                    }
                    listed = golf_route._build_graded_tournament(
                        "test_open", [market_row], {"start_date": "2026-07-16", "end_date": sched_end}
                    )
                    assert listed is not None
                    golf_route._enrich_with_schedule([listed], {"test_open": sched})
                    listed["champion"] = "Champ One"

                    class _StrictPreDbShim:
                        def __init__(self, real_adb):
                            self._real = real_adb

                        async def execute(self, stmt, params=None, *args, **kwargs):
                            if "LATERAL" in str(stmt):
                                return []  # strict `< cutoff` excludes exact 5 AM reading
                            return await self._real.execute(stmt, params, *args, **kwargs)

                    pg_db = _StrictPreDbShim(adb)
                    await golf_route._attach_pregame(pg_db, [listed], {"test_open": [market_row]}, as_of_now)
                    assert listed["pregame_as_of"] == first_tee.isoformat()
                    assert listed["pregame_cutoff_basis"] == "first_play"
                    if recover_settled:
                        listed.pop("settled_at", None)
                    listed_base, listed_low = await golf_route._load_golf_expectation_context(
                        tournament=listed, live_state="settled", live_meta={},
                        winner_market_ids=[10], db=adb,
                    )
                    assert "champ one" not in listed_base
                    assert listed_low == pytest.approx(0.01)

                    class _CompletedDbShim:
                        def __init__(self, real_pg_db):
                            self._real = real_pg_db
                            self._call = 0

                        async def execute(self, stmt, *args, **kwargs):
                            self._call += 1
                            if self._call == 1:
                                return _AsyncResultWrapper(SimpleNamespace(all=lambda: [market_row]))
                            if self._call == 2:
                                return _AsyncResultWrapper(
                                    SimpleNamespace(
                                        scalars=lambda: SimpleNamespace(
                                            unique=lambda: SimpleNamespace(all=lambda: [market_row])
                                        )
                                    )
                                )
                            return await self._real.execute(stmt, *args, **kwargs)

                    reopened = await golf_route._build_completed_tournament(
                        "test-open", _CompletedDbShim(pg_db), golf_data={"pga_schedule": [sched]}
                    )
                    assert reopened is not None
                    assert reopened["pregame_as_of"] == first_tee.isoformat()
                    assert reopened["pregame_cutoff_basis"] == "first_play"
                    reopened["champion"] = reopened.get("champion") or "Champ One"
                    if recover_settled:
                        reopened.pop("settled_at", None)
                    reopened_base, reopened_low = await golf_route._load_golf_expectation_context(
                        tournament=reopened, live_state="settled", live_meta={},
                        winner_market_ids=[10], db=adb,
                    )
                    assert "champ one" not in reopened_base
                    assert reopened_low == pytest.approx(0.01)
                    session.close()

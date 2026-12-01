"""#14086 — Scheduled games stay on Sports and Discover through listed tip-off until live.

Done when:
1. A scheduled game remains eligible inside ``SCHEDULED_TIPOFF_GRACE`` (25m) past
   its listed ``commence_time`` and drops once past that bound (both directions).
2. Both Discover paths — ``_imminent_marquee_kickoff_ids`` (preventing
   score-35 demotion + noise-filter pruning) and ``tonights_games.lead_with_tonights_games``
   — honor the same ``SCHEDULED_TIPOFF_GRACE`` floor and refuse past-grace lag.
3. Sports "All" ordering keeps the game in Block 2 (imminent) inside grace and
   moves past-grace rows out.
4. Highlight scoring & reason copy keep imminent urgency and say
   ``"Starting soon"`` / ``"Starting soon — close matchup"`` while past tip-off,
   never ``"Starting in under an hour"`` (which stays limited to future
   ``0 < hours_until <= 1``).
5. ``_candidate_tag_counts`` evaluates ``candidate_window_conditions`` directly
   (zero hand-written duplicate SQL predicate) and agrees on inside- vs
   past-grace scheduled rows.
"""

from __future__ import annotations

import copy
import inspect
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ARRAY as PG_ARRAY, JSONB as PG_JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models import Event, Sport
from app.models.models import Base
from app.routes import feed as feed_module
from app.utils.feed_event_candidates import (
    SCHEDULED_TIPOFF_GRACE,
    candidate_window_conditions,
    event_candidate_ids,
)
from app.utils.feed_reasons import generate_event_reason
from app.utils.highlights import compute_highlight, get_highlight_label
from app.utils.sports_all_order import order_sports_all_feed
from app.utils.tonights_games import compose_lead


@compiles(PG_JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):  # pragma: no cover
    return "JSON"


@compiles(PG_ARRAY, "sqlite")
def _compile_array_sqlite(type_, compiler, **kw):  # pragma: no cover
    return "JSON"


# Keep fixture date well clear of today (pin clock explicitly in every call).
NOW = datetime(2026, 8, 21, 19, 0, 0, tzinfo=timezone.utc)


def _sqlite_session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine)


def test_candidate_pool_keeps_scheduled_inside_grace_and_drops_past_grace():
    """Done-when #5 (gotcha #43): both directions on SQLite for regular and marquee arms."""
    with _sqlite_session() as db:
        db.add_all(
            [
                Sport(id=1, key="basketball_nba", name="NBA"),
                Sport(id=2, key="soccer_sweden_superettan", name="Superettan"),
                # Marquee inside grace (5 min and exact 25 min past tip-off)
                Event(
                    id=101,
                    sport_id=1,
                    external_id="e101",
                    home_team_name="Detroit Pistons",
                    away_team_name="Denver Nuggets",
                    commence_time=NOW - timedelta(minutes=5),
                    status="scheduled",
                ),
                Event(
                    id=102,
                    sport_id=1,
                    external_id="e102",
                    home_team_name="Charlotte Hornets",
                    away_team_name="Washington Wizards",
                    commence_time=NOW - SCHEDULED_TIPOFF_GRACE,
                    status="scheduled",
                ),
                # Marquee past grace (26 min and 8h past listed start -> never started)
                Event(
                    id=103,
                    sport_id=1,
                    external_id="e103",
                    home_team_name="Brooklyn Nets",
                    away_team_name="Oklahoma City Thunder",
                    commence_time=NOW - SCHEDULED_TIPOFF_GRACE - timedelta(minutes=1),
                    status="scheduled",
                ),
                Event(
                    id=104,
                    sport_id=1,
                    external_id="e104",
                    home_team_name="Houston Rockets",
                    away_team_name="Los Angeles Lakers",
                    commence_time=NOW - timedelta(hours=8),
                    status="scheduled",
                ),
                # Non-marquee regular arm inside (10m) vs past (26m)
                Event(
                    id=201,
                    sport_id=2,
                    external_id="e201",
                    home_team_name="Team A",
                    away_team_name="Team B",
                    commence_time=NOW - timedelta(minutes=10),
                    status="scheduled",
                ),
                Event(
                    id=202,
                    sport_id=2,
                    external_id="e202",
                    home_team_name="Team C",
                    away_team_name="Team D",
                    commence_time=NOW - SCHEDULED_TIPOFF_GRACE - timedelta(minutes=1),
                    status="scheduled",
                ),
            ]
        )
        db.commit()

        conditions = candidate_window_conditions(
            now=NOW,
            live_start_cutoff=NOW + timedelta(hours=1),
            upcoming_cutoff=NOW + timedelta(hours=12),
            recent_cutoff=NOW - timedelta(hours=24),
            marquee_upcoming_cutoff=NOW + timedelta(hours=36),
            marquee_sport_keys=("basketball_nba",),
        )
        stmt = event_candidate_ids(conditions)
        selected = set(db.execute(stmt).scalars().all())

        assert 101 in selected, "5m past listed tip-off must stay in candidate pool"
        assert 102 in selected, "exact SCHEDULED_TIPOFF_GRACE boundary stays in pool"
        assert 201 in selected, "10m past listed start on non-marquee arm stays in pool"
        assert 103 not in selected, "26m past tip-off must leave candidate pool"
        assert 104 not in selected, "8h past never-started scheduled game must not stay"
        assert 202 not in selected, "non-marquee 26m past tip-off must leave pool"


def _discover_marquee_card(event_id: int, minutes_to_tip: float) -> dict:
    return {
        "type": "event",
        "score": 40,
        "_rank_score": 40.0,
        "_sort_time": 0,
        "headline": None,
        "data": {
            "id": event_id,
            "sport": "basketball_nba",
            "status": "scheduled",
            "event_tags": ["tier:1", "class:pro_major"],
            "home_team": "Detroit Pistons",
            "away_team": "Denver Nuggets",
            "home_team_data": {"logo_small": "h"},
            "away_team_data": {"logo_small": "a"},
            "commence_time": (NOW + timedelta(minutes=minutes_to_tip))
            .isoformat()
            .replace("+00:00", "Z"),
        },
    }


def _futures_card(i: int, score: float = 80.0) -> dict:
    return {
        "type": "futures",
        "score": score,
        "_rank_score": score,
        "_sort_time": 0,
        "headline": f"Market {i}",
        "data": {"id": 95_000 + i, "name": f"Market {i}"},
    }


@pytest.mark.parametrize(
    ("minutes_to_tip", "should_survive"),
    [
        (-5, True),
        (-20, True),
        (-25, True),
        (-26, False),
        (-60, False),
    ],
)
def test_discover_imminent_and_tonights_games_keep_tipoff_window_and_drop_past_grace(
    minutes_to_tip: float, should_survive: bool
):
    """Discover protection + tonight's-games lead agree cleanly around 25m grace."""
    card = _discover_marquee_card(event_id=8801, minutes_to_tip=minutes_to_tip)
    items = copy.deepcopy([card] + [_futures_card(i) for i in range(6)])

    kickoff_ids = feed_module._imminent_marquee_kickoff_ids(items, NOW)
    feed_module._demote_non_exceptional_discover_events(items, set(), kickoff_ids)
    filtered = feed_module._filter_discover_event_noise(items, set(), kickoff_ids)
    led = compose_lead(
        filtered,
        NOW,
        include_tonights_games=True,
        protected_event_ids=kickoff_ids,
    )

    surviving_ids = [
        (it.get("data") or {}).get("id") for it in led if it.get("type") == "event"
    ]
    if should_survive:
        assert 8801 in kickoff_ids
        assert 8801 in surviving_ids
        assert led[0]["data"]["id"] == 8801
    else:
        assert 8801 not in kickoff_ids
        assert 8801 not in surviving_ids


def test_sports_all_order_keeps_scheduled_game_in_imminent_block_through_25m():
    """Sports All Block 2 keeps a scheduled game 20m past start ahead of recent finals."""
    past_5m = {
        "type": "event",
        "score": 55,
        "data": {
            "id": 1,
            "sport": "basketball_nba",
            "status": "scheduled",
            "commence_time": (NOW - timedelta(minutes=5)).isoformat(),
        },
    }
    past_20m = {
        "type": "event",
        "score": 50,
        "data": {
            "id": 2,
            "sport": "basketball_nba",
            "status": "scheduled",
            "commence_time": (NOW - timedelta(minutes=20)).isoformat(),
        },
    }
    past_26m = {
        "type": "event",
        "score": 90,
        "data": {
            "id": 3,
            "sport": "basketball_nba",
            "status": "scheduled",
            "commence_time": (NOW - timedelta(minutes=26)).isoformat(),
        },
    }
    recent_final = {
        "type": "event",
        "score": 95,
        "data": {
            "id": 4,
            "sport": "basketball_nba",
            "status": "completed",
            "commence_time": (NOW - timedelta(hours=3)).isoformat(),
        },
    }

    ordered = order_sports_all_feed(
        [recent_final, past_26m, past_20m, past_5m],
        now=NOW,
    )
    ordered_ids = [item["data"]["id"] for item in ordered]
    # Imminent (5m & 20m past) sit ahead of recent_final, while 26m past drops behind finals.
    assert ordered_ids.index(1) < ordered_ids.index(4)
    assert ordered_ids.index(2) < ordered_ids.index(4)
    assert ordered_ids.index(4) < ordered_ids.index(3)


def test_past_listed_start_scheduled_game_never_says_starting_in_under_an_hour():
    """Done-when #2: past listed start says 'Starting soon' (or '— close matchup'), never 'Starting in under an hour'."""
    for mins_past in (0, 5, 12, 25):
        commence = NOW - timedelta(minutes=mins_past)
        # Non-close scheduled game inside tip-off grace
        hi = compute_highlight(
            status="scheduled",
            commence_time=commence,
            sport_key="basketball_nba",
            current_home_prob=0.72,
            current_away_prob=0.28,
            opening_home_prob=0.72,
            opening_away_prob=0.28,
            now=NOW,
        )
        assert not hi.flags.is_live
        assert not hi.flags.is_starting_very_soon
        assert hi.flags.is_awaiting_start
        reason = generate_event_reason(
            home_team="Pistons",
            away_team="Nuggets",
            status="scheduled",
            highlight_reasons=hi.reasons,
            home_probability=0.72,
            away_probability=0.28,
            opening_home_prob=0.72,
            opening_away_prob=0.28,
            sport="basketball_nba",
            now=NOW,
        )
        assert reason == "Starting soon"
        assert "under an hour" not in reason.lower()

        # Close matchup inside tip-off grace still keeps closeness urgency
        hi_close = compute_highlight(
            status="scheduled",
            commence_time=commence,
            sport_key="basketball_nba",
            current_home_prob=0.52,
            current_away_prob=0.48,
            opening_home_prob=0.52,
            opening_away_prob=0.48,
            now=NOW,
        )
        assert get_highlight_label(hi_close) == "Close matchup"
        reason_close = generate_event_reason(
            home_team="Pistons",
            away_team="Nuggets",
            status="scheduled",
            highlight_reasons=hi_close.reasons,
            home_probability=0.52,
            away_probability=0.48,
            opening_home_prob=0.52,
            opening_away_prob=0.48,
            sport="basketball_nba",
            now=NOW,
        )
        assert reason_close == "Starting soon — close matchup"

    # Control: 10 minutes BEFORE scheduled start still says "Starting in under an hour".
    hi_future = compute_highlight(
        status="scheduled",
        commence_time=NOW + timedelta(minutes=10),
        sport_key="basketball_nba",
        current_home_prob=0.72,
        current_away_prob=0.28,
        opening_home_prob=0.72,
        opening_away_prob=0.28,
        now=NOW,
    )
    assert (
        generate_event_reason(
            home_team="Pistons",
            away_team="Nuggets",
            status="scheduled",
            highlight_reasons=hi_future.reasons,
            home_probability=0.72,
            away_probability=0.28,
            opening_home_prob=0.72,
            opening_away_prob=0.28,
            sport="basketball_nba",
            now=NOW,
        )
        == "Starting in under an hour"
    )


def test_candidate_tag_counts_shares_candidate_window_conditions():
    """Done-when #3: categories count calls candidate_window_conditions, not a hand-written copy."""
    src = inspect.getsource(feed_module._candidate_tag_counts)
    assert "candidate_window_conditions(" in src
    assert "e.status = 'scheduled'" not in src


@pytest.mark.asyncio
async def test_candidate_tag_counts_counts_past_tip_inside_grace_and_excludes_past_grace(
    monkeypatch,
):
    """Categories candidate query counts 5m-past scheduled game and skips 26m-past game."""

    class _FakeDateTime:
        @classmethod
        def now(cls, tz=None):
            return NOW if tz is not None else NOW.replace(tzinfo=None)

    captured_sql: list[str] = []

    class _MockAsyncDB:
        async def execute(self, stmt, params=None):
            captured_sql.append(str(stmt))
            class _R:
                @staticmethod
                def all():
                    return []
            return _R()

    monkeypatch.setattr(feed_module, "datetime", _FakeDateTime)
    await feed_module._candidate_tag_counts(_MockAsyncDB())
    assert len(captured_sql) == 2

    # Compile & run the exact SQLAlchemy statement against SQLite to prove end-to-end filtering.
    class _SyncCapture:
        stmts = []

        async def execute(self, stmt, params=None):
            self.stmts.append(stmt)
            class _R:
                @staticmethod
                def all():
                    return []
            return _R()

    cap = _SyncCapture()
    await feed_module._candidate_tag_counts(cap)
    events_stmt = cap.stmts[0]
    compiled_pg = str(events_stmt.compile(dialect=postgresql.dialect()))
    assert "GROUP BY 1" in compiled_pg
    assert "FROM events" in compiled_pg

    # Execute the compiled statement on SQLite (stripping '+00:00' only if needed
    # for SQLite naive storage comparison? No — verify direct execution works).
    with _sqlite_session() as db:
        db.add_all(
            [
                Sport(id=1, key="basketball_nba", name="NBA"),
                Event(
                    id=1,
                    sport_id=1,
                    external_id="c1",
                    home_team_name="Pistons",
                    away_team_name="Nuggets",
                    commence_time=NOW - timedelta(minutes=5),
                    status="scheduled",
                ),
                Event(
                    id=2,
                    sport_id=1,
                    external_id="c2",
                    home_team_name="Nets",
                    away_team_name="Thunder",
                    commence_time=NOW - SCHEDULED_TIPOFF_GRACE - timedelta(minutes=1),
                    status="scheduled",
                ),
            ]
        )
        db.commit()
        rows = db.execute(events_stmt).all()
        counts = {row.category: row.cnt for row in rows}
        assert counts == {"basketball": 1}

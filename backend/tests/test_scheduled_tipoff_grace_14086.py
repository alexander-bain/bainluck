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
from app.utils import tonights_games
from app.utils.feed_reasons import generate_event_reason
from app.utils.highlights import WEIGHTS, compute_highlight, get_highlight_label
from app.utils.sports_all_order import order_sports_all_feed
from app.utils.tonights_games import SOON_WINDOW_HOURS, compose_lead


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
    """Categories candidate query counts 5m-past, 20h marquee NFL, and skips 26m-past/20h non-marquee."""

    class _FakeDateTime:
        @classmethod
        def now(cls, tz=None):
            return NOW if tz is not None else NOW.replace(tzinfo=None)

    # Capture (stmt, params) emitted by _candidate_tag_counts and execute on SQLite.
    class _SyncCapture:
        calls: list[tuple] = []

        async def execute(self, stmt, params=None):
            self.calls.append((stmt, params or {}))

            class _R:
                @staticmethod
                def all():
                    return []

            return _R()

    monkeypatch.setattr(feed_module, "datetime", _FakeDateTime)
    cap = _SyncCapture()
    await feed_module._candidate_tag_counts(cap)
    assert len(cap.calls) == 2

    events_stmt, events_params = cap.calls[0]
    compiled_pg = str(events_stmt.compile(dialect=postgresql.dialect()))
    assert "GROUP BY 1" in compiled_pg
    assert "FROM events" in compiled_pg

    with _sqlite_session() as db:
        db.add_all(
            [
                Sport(id=1, key="basketball_nba", name="NBA"),
                Sport(id=2, key="americanfootball_nfl", name="NFL"),
                Sport(id=3, key="soccer_sweden_superettan", name="Superettan"),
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
                # Tomorrow's NFL game: outside regular 12h window, inside 36h marquee window.
                Event(
                    id=3,
                    sport_id=2,
                    external_id="c3",
                    home_team_name="Chiefs",
                    away_team_name="Bills",
                    commence_time=NOW + timedelta(hours=20),
                    status="scheduled",
                ),
                # Tomorrow's non-marquee soccer game at +20h: outside regular 12h window.
                Event(
                    id=4,
                    sport_id=3,
                    external_id="c4",
                    home_team_name="Team E",
                    away_team_name="Team F",
                    commence_time=NOW + timedelta(hours=20),
                    status="scheduled",
                ),
            ]
        )
        db.commit()
        rows = db.execute(events_stmt, events_params).all()
        counts = {row.category: row.cnt for row in rows}
        assert counts == {"basketball": 1, "football": 1}


@pytest.mark.asyncio
async def test_candidate_tag_counts_sql_text_is_identical_one_minute_apart(
    monkeypatch,
):
    """#14115 Done-when #4: SQL text is identical across calls 1 minute apart; times live in params."""
    current = {"now": NOW}

    class _MovingDateTime:
        @classmethod
        def now(cls, tz=None):
            t = current["now"]
            return t if tz is not None else t.replace(tzinfo=None)

    calls: list[tuple] = []

    class _SyncCapture:
        async def execute(self, stmt, params=None):
            calls.append((stmt, params or {}))

            class _R:
                @staticmethod
                def all():
                    return []

            return _R()

    monkeypatch.setattr(feed_module, "datetime", _MovingDateTime)
    await feed_module._candidate_tag_counts(_SyncCapture())
    current["now"] = NOW + timedelta(minutes=1)
    await feed_module._candidate_tag_counts(_SyncCapture())

    assert len(calls) == 4
    stmt_t1, params_t1 = calls[0]
    stmt_t2, params_t2 = calls[2]
    assert str(stmt_t1) == str(stmt_t2)
    assert str(stmt_t1.compile(dialect=postgresql.dialect())) == str(
        stmt_t2.compile(dialect=postgresql.dialect())
    )
    assert params_t1 != params_t2


def test_tonights_games_is_eligible_and_promotes_card_past_listed_start():
    """#14115 Fault 1: tonights_games._is_eligible keeps scheduled game past listed start through grace."""
    card_5m = _discover_marquee_card(event_id=8901, minutes_to_tip=-5)
    card_25m = _discover_marquee_card(event_id=8902, minutes_to_tip=-25)
    card_26m = _discover_marquee_card(event_id=8903, minutes_to_tip=-26)

    assert tonights_games._is_eligible(card_5m, NOW, SOON_WINDOW_HOURS) is True
    assert tonights_games._is_eligible(card_25m, NOW, SOON_WINDOW_HOURS) is True
    assert tonights_games._is_eligible(card_26m, NOW, SOON_WINDOW_HOURS) is False

    # Place card at the END so compose_lead must actively promote it to index 0.
    deck = [_futures_card(i) for i in range(4)] + [copy.deepcopy(card_5m)]
    led = compose_lead(deck, NOW, include_tonights_games=True)
    assert led[0]["data"]["id"] == 8901

    stale_deck = [_futures_card(i) for i in range(4)] + [copy.deepcopy(card_26m)]
    stale_led = compose_lead(stale_deck, NOW, include_tonights_games=True)
    assert stale_led[0]["data"]["id"] != 8903


@pytest.mark.parametrize("mins_past", [26, 60, 300])
def test_compute_highlight_refuses_awaiting_start_past_grace_at_1h_and_5h(
    mins_past: int,
):
    """#14115 Fault 2: past SCHEDULED_TIPOFF_GRACE (26m, 1h, 5h), awaiting_start must NOT fire."""
    hi = compute_highlight(
        status="scheduled",
        commence_time=NOW - timedelta(minutes=mins_past),
        sport_key="basketball_nba",
        current_home_prob=0.72,
        current_away_prob=0.28,
        opening_home_prob=0.72,
        opening_away_prob=0.28,
        now=NOW,
    )
    assert not hi.flags.is_awaiting_start
    assert "awaiting_start" not in hi.reasons
    assert hi.primary_reason != "Starting soon"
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
    assert reason != "Starting soon"


def test_short_label_primary_reason_is_starting_soon_at_5m_past_and_not_at_1h_past():
    """#14115 Fault 3 + Done-when #3 (gotcha 43): 5m past says 'Starting soon', 1h past does not."""
    hi_5m = compute_highlight(
        status="scheduled",
        commence_time=NOW - timedelta(minutes=5),
        sport_key="basketball_nba",
        current_home_prob=0.72,
        current_away_prob=0.28,
        opening_home_prob=0.72,
        opening_away_prob=0.28,
        now=NOW,
    )
    assert hi_5m.primary_reason == "Starting soon"
    assert "under an hour" not in (hi_5m.primary_reason or "").lower()

    hi_1h = compute_highlight(
        status="scheduled",
        commence_time=NOW - timedelta(hours=1),
        sport_key="basketball_nba",
        current_home_prob=0.72,
        current_away_prob=0.28,
        opening_home_prob=0.72,
        opening_away_prob=0.28,
        now=NOW,
    )
    assert hi_1h.primary_reason != "Starting soon"
    assert hi_1h.primary_reason is None


def test_compute_highlight_keeps_awaiting_start_score_boost():
    """#14115 Fault 5: scheduled game inside grace keeps starting_soon_3h + starting_soon_1h boost."""
    kwargs = dict(
        status="scheduled",
        sport_key="basketball_nba",
        current_home_prob=0.72,
        current_away_prob=0.28,
        opening_home_prob=0.72,
        opening_away_prob=0.28,
        now=NOW,
    )
    hi_5m = compute_highlight(commence_time=NOW - timedelta(minutes=5), **kwargs)
    hi_1h = compute_highlight(commence_time=NOW - timedelta(hours=1), **kwargs)
    hi_future_10m = compute_highlight(
        commence_time=NOW + timedelta(minutes=10), **kwargs
    )

    expected_boost = WEIGHTS["starting_soon_3h"] + WEIGHTS["starting_soon_1h"]
    assert hi_5m.score - hi_1h.score == expected_boost
    assert hi_5m.score == hi_future_10m.score


def test_compute_highlight_closeness_counts_inside_tipoff_grace_without_trend():
    """#14115 Fault 6: closeness stays interesting inside grace even when no_trend_data is False."""
    # Delta = 0.01 (>= 0.005 so no_trend_data=False, < 0.05 so has_movement=False,
    # and both opening & current sit inside [0.40, 0.60] so opening_was_close=True).
    kwargs = dict(
        status="scheduled",
        sport_key="basketball_nba",
        current_home_prob=0.51,
        current_away_prob=0.49,
        opening_home_prob=0.50,
        opening_away_prob=0.50,
        now=NOW,
    )
    hi_5m = compute_highlight(commence_time=NOW - timedelta(minutes=5), **kwargs)
    hi_1h = compute_highlight(commence_time=NOW - timedelta(hours=1), **kwargs)

    assert "close_matchup" in hi_5m.reasons
    assert "very_close" in hi_5m.reasons
    assert get_highlight_label(hi_5m) == "Close matchup"
    assert "close_matchup" not in hi_1h.reasons
    assert "very_close" not in hi_1h.reasons
    expected_diff = (
        WEIGHTS["starting_soon_3h"]
        + WEIGHTS["starting_soon_1h"]
        + WEIGHTS["close_matchup"]
        + WEIGHTS["very_close"]
    )
    assert hi_5m.score - hi_1h.score == expected_diff

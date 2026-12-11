"""Decision 763: A & Call 298 (#15527) guards: live market consensus outlier exclusion.

In live play only, when Kalshi and Polymarket both pass the blend's checks,
were updated within ``LIVE_MARKET_CONSENSUS_MAX_LAG_SECONDS`` (120 s) of the
freshest stamped source, and agree within ``LIVE_MARKET_CONSENSUS_AGREE`` (5 pp),
any non-market source more than ``LIVE_MARKET_CONSENSUS_FAR`` (20 pp) from both
sits out of the live number until it moves back into range. While sportsbooks sit
out under this rule, ``current_odds`` (and `/history`
``pm_spread_data.projected_final``) carry no sportsbook projected score (Call 298).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import asyncio
import gc
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.models.models import Event, OddsSnapshot, Sport, WinProbSnapshot
from app.routes import events as events_route
from app.utils import aggregation as agg
from app.utils.card_projected_pair import (
    LIVE_PROJECTION_KEY,
    attach_card_projected_pair,
    card_projected_pair,
    card_projection_card,
    event_live_projection,
    withhold_live_projected_score,
)
from app.utils.probability_eligibility import (
    ELIGIBILITY_KEY,
    ELIGIBILITY_RECORD_VERSION,
    INELIGIBLE,
)
from app.utils.proven_duplicates import FoldedBlendView
from tests.test_series_fold_3810 import (
    blend_fold_row,
    fold_row,
    is_blend_fold,
    is_series_fold,
)


@pytest.fixture(scope="module", autouse=True)
def _leave_event_loop_and_caches_as_found():
    """Dispose/reset any loop or process-level route cache touched by this module."""
    prior_policy = asyncio.get_event_loop_policy()
    prior_detail_keys = set(getattr(events_route, "_event_detail_cache", {}).keys())
    try:
        yield
    finally:
        detail_cache = getattr(events_route, "_event_detail_cache", None)
        if isinstance(detail_cache, dict):
            for key in set(detail_cache.keys()) - prior_detail_keys:
                detail_cache.pop(key, None)
        try:
            loop = prior_policy.get_event_loop()
            if loop is not None and not loop.is_closed():
                loop.close()
        except RuntimeError:
            pass
        asyncio.set_event_loop(None)
        asyncio.set_event_loop_policy(prior_policy)
        gc.collect()


T0 = datetime(2026, 12, 11, 4, 19, 0, tzinfo=timezone.utc)
KICKOFF = T0 - timedelta(hours=2)


def _patch_now(monkeypatch: pytest.MonkeyPatch, target_now: datetime) -> None:
    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return target_now if tz is not None else target_now.replace(tzinfo=None)

    monkeypatch.setattr(agg, "datetime", _FixedDatetime)


def _stamped(value: float, offset_s: float = 0.0, **extra) -> dict:
    stamp = (T0 + timedelta(seconds=offset_s)).isoformat()
    return {"value": value, "updated_at": stamp, **extra}


def _specimen_bag(*, betting: float = 0.435, espn: float = 0.309, model: float = 0.244) -> dict:
    return {
        "kalshi": _stamped(0.010, 0),
        "polymarket": _stamped(0.005, -3),
        "betting": _stamped(betting, -60),
        "espn": _stamped(espn, -26),
        "stat_model": _stamped(model, -26),
    }


def _fake_event(sources: dict, status: str = "live", commence_time: datetime = KICKOFF):
    return SimpleNamespace(
        id=990001,
        status=status,
        commence_time=commence_time,
        start_time_source="schedule",
        win_probability_sources=sources,
    )


def _real_event(sources: dict, *, status: str = "live") -> Event:
    ev = Event(
        id=990001,
        sport_id=1,
        home_team_name="Bayfront Hawks",
        away_team_name="Northshore Falcons",
        commence_time=KICKOFF,
        commence_time_source="espn",
        status=status,
        win_probability_sources=sources,
        period="Q4",
        box_score_data=None,
    )
    ev.sport = Sport(id=1, key="americanfootball_nfl", name="NFL")
    return ev


def _odds_data(home_prob: float = 0.435) -> dict:
    return {
        "aggregated": {
            "home_probability": home_prob,
            "away_probability": round(1.0 - home_prob, 6),
            "home_spread": 2.5,
            "over_under": 21.5,
            "projected_home_score": 11.0,
            "projected_away_score": 11.0,
            "bookmaker_count": 2,
        },
        "captured_at": T0,
        "snapshots": [],
        "all_snapshots": [],
    }


def _live_snapshot(event_id: int = 990001, offset_s: float = -30.0) -> OddsSnapshot:
    return OddsSnapshot(
        event_id=event_id,
        bookmaker="fanduel",
        captured_at=T0 + timedelta(seconds=offset_s),
        valid_until=T0 + timedelta(seconds=offset_s),
        home_moneyline=130,
        away_moneyline=-150,
        home_win_probability=0.435,
        away_win_probability=0.565,
        home_spread=1.5,
        over_under=20.5,
        projected_home_score=9.5,
        projected_away_score=11.0,
    )


class TestLiveMarketConsensusRule763A:
    def test_specimen_shaped_bag_drops_outlier_sources_to_markets_range(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        ev = _fake_event(_specimen_bag())
        inputs: list[tuple[str, float]] = []
        prob, tier = agg.compute_aggregate_probability_tiered(
            ev, "live", source_inputs=inputs
        )
        assert tier == agg.TIER_SOURCES
        assert prob == pytest.approx(0.0075, abs=1e-6)
        assert dict(inputs) == {"kalshi": 0.010, "polymarket": 0.005}
        assert agg.sportsbooks_sitting_out_live_blend(ev, "live") is True

    def test_rejoins_when_source_moves_within_far_threshold(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        # First ESPN moves down to 0.1% while books (43.5%) and model (24.4%) stay out.
        ev_espn_back = _fake_event(_specimen_bag(espn=0.001))
        inputs: list[tuple[str, float]] = []
        prob, _ = agg.compute_aggregate_probability_tiered(
            ev_espn_back, "live", source_inputs=inputs
        )
        assert set(dict(inputs)) == {"kalshi", "polymarket", "espn"}
        assert 0.001 <= prob <= 0.010
        assert agg.sportsbooks_sitting_out_live_blend(ev_espn_back, "live") is True

        # Then books move within 20pp of Polymarket/Kalshi (e.g. 14.0%) and rejoin.
        ev_books_back = _fake_event(_specimen_bag(betting=0.140, espn=0.001))
        inputs_back: list[tuple[str, float]] = []
        prob_back, _ = agg.compute_aggregate_probability_tiered(
            ev_books_back, "live", source_inputs=inputs_back
        )
        assert "betting" in dict(inputs_back)
        assert prob_back > 0.04
        assert agg.sportsbooks_sitting_out_live_blend(ev_books_back, "live") is False

    def test_source_18_points_away_stays_in(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        # 18.0 pp from Kalshi (0.010) and 18.5 pp from Polymarket (0.005): <= 20 pp FAR.
        ev = _fake_event(_specimen_bag(betting=0.185, espn=0.190, model=0.188))
        inputs: list[tuple[str, float]] = []
        agg.compute_aggregate_probability_tiered(ev, "live", source_inputs=inputs)
        assert set(dict(inputs)) == {
            "kalshi",
            "polymarket",
            "betting",
            "espn",
            "stat_model",
        }
        assert agg.sportsbooks_sitting_out_live_blend(ev, "live") is False

    def test_markets_five_minutes_older_than_books_do_not_trigger(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        # Halted/stale markets (5 min = 300 s behind fresh books) keep weight under the
        # 10-min recency grace, yet must NOT push out fresh moving sources (> 120 s lag).
        halted = {
            "kalshi": _stamped(0.010, -300),
            "polymarket": _stamped(0.005, -300),
            "betting": _stamped(0.435, 0),
            "espn": _stamped(0.309, -20),
            "stat_model": _stamped(0.244, -20),
        }
        ev = _fake_event(halted)
        inputs: list[tuple[str, float]] = []
        agg.compute_aggregate_probability_tiered(ev, "live", source_inputs=inputs)
        assert set(dict(inputs)) == {
            "kalshi",
            "polymarket",
            "betting",
            "espn",
            "stat_model",
        }
        assert agg.sportsbooks_sitting_out_live_blend(ev, "live") is False

        # One halted market (kalshi 5 min behind, polymarket fresh) also does not fire.
        one_halted = {**halted, "polymarket": _stamped(0.005, -10)}
        assert agg.sportsbooks_sitting_out_live_blend(_fake_event(one_halted), "live") is False

        # Live chart series with markets 5 min older than books keeps books in too.
        t_live_m = KICKOFF + timedelta(minutes=5)
        t_live_b = KICKOFF + timedelta(minutes=10)
        series = agg.compute_aggregated_probability(
            {
                "kalshi": [agg.TimestampedProb(t_live_m, 0.010)],
                "polymarket": [agg.TimestampedProb(t_live_m, 0.005)],
                "betting": [agg.TimestampedProb(t_live_b, 0.435)],
            },
            bucket_seconds=60,
            pregame_until=KICKOFF,
            live_blend=True,
        )
        assert series[-1].home_probability > 0.10

    def test_disagreeing_markets_keep_normal_live_blend(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        sources = {
            "kalshi": _stamped(0.025, 0),
            "polymarket": _stamped(0.455, -3),
            "betting": _stamped(0.435, -60),
            "espn": _stamped(0.309, -26),
            "stat_model": _stamped(0.244, -26),
        }
        ev = _fake_event(sources)
        inputs: list[tuple[str, float]] = []
        prob, _ = agg.compute_aggregate_probability_tiered(
            ev, "live", source_inputs=inputs
        )
        assert set(dict(inputs)) == {"kalshi", "polymarket", "betting", "espn", "stat_model"}
        expected_blend = round(
            sum(
                sources[k]["value"] * agg._live_base_weight(k)
                for k in ("kalshi", "polymarket", "betting", "espn", "stat_model")
            )
            / sum(
                agg._live_base_weight(k)
                for k in ("kalshi", "polymarket", "betting", "espn", "stat_model")
            ),
            6,
        )
        assert prob == pytest.approx(expected_blend, abs=1e-6)
        assert agg.sportsbooks_sitting_out_live_blend(ev, "live") is False

    def test_markets_agreeing_just_outside_5pp_do_not_trigger(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        sources = _specimen_bag()
        sources["kalshi"] = _stamped(0.066, 0)
        sources["polymarket"] = _stamped(0.010, -3)  # 5.6 pp apart > 5 pp AGREE
        ev = _fake_event(sources)
        assert agg.sportsbooks_sitting_out_live_blend(ev, "live") is False

    def test_all_sources_close_keeps_normal_blend(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        ev = _fake_event(_specimen_bag(betting=0.020, espn=0.015, model=0.012))
        inputs: list[tuple[str, float]] = []
        agg.compute_aggregate_probability_tiered(ev, "live", source_inputs=inputs)
        assert set(dict(inputs)) == {"kalshi", "polymarket", "betting", "espn", "stat_model"}
        assert agg.sportsbooks_sitting_out_live_blend(ev, "live") is False

    def test_missing_or_ineligible_market_keeps_normal_blend(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        no_poly = _specimen_bag()
        no_poly.pop("polymarket")
        assert agg.sportsbooks_sitting_out_live_blend(_fake_event(no_poly), "live") is False

        refused_poly = _specimen_bag()
        refused_poly["polymarket"] = {
            **_stamped(0.005, -3),
            ELIGIBILITY_KEY: {
                "v": ELIGIBILITY_RECORD_VERSION,
                "status": INELIGIBLE,
                "rule": "wrong_market",
            },
        }
        assert agg.sportsbooks_sitting_out_live_blend(_fake_event(refused_poly), "live") is False

        stale_poly = _specimen_bag()
        stale_poly["polymarket"] = _stamped(0.005, -2500)  # 41.7 min stale -> weight 0
        assert agg.sportsbooks_sitting_out_live_blend(_fake_event(stale_poly), "live") is False

    def test_pregame_and_settled_are_unchanged(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        bag = _specimen_bag()
        pregame_ev = _fake_event(
            bag, status="scheduled", commence_time=T0 + timedelta(hours=2)
        )
        inputs_pre: list[tuple[str, float]] = []
        prob_pre, _ = agg.compute_aggregate_probability_tiered(
            pregame_ev, "scheduled", source_inputs=inputs_pre
        )
        assert prob_pre == pytest.approx(0.309, abs=1e-6)  # median untouched
        assert agg.sportsbooks_sitting_out_live_blend(pregame_ev, "scheduled") is False

        settled_bag = {**bag, "final_result": _stamped(0.0, 5)}
        settled_ev = _fake_event(settled_bag, status="completed")
        prob_done, _ = agg.compute_aggregate_probability_tiered(settled_ev, "completed")
        settled_no_markets = {
            k: v for k, v in settled_bag.items() if k not in ("kalshi", "polymarket")
        }
        assert prob_done == pytest.approx(
            agg.compute_aggregate_probability_tiered(
                _fake_event(settled_no_markets, status="completed"), "completed"
            )[0],
            abs=1e-6,
        )
        assert agg.sportsbooks_sitting_out_live_blend(settled_ev, "completed") is False

    def test_chart_aggregate_series_matches_live_rule_only_in_live_buckets(self) -> None:
        t_pre = KICKOFF - timedelta(minutes=2)
        t_live_out = KICKOFF + timedelta(minutes=5)
        t_live_back = KICKOFF + timedelta(minutes=8)
        sources = {
            "kalshi": [
                agg.TimestampedProb(t_pre, 0.010),
                agg.TimestampedProb(t_live_out, 0.010),
                agg.TimestampedProb(t_live_back, 0.010),
            ],
            "polymarket": [
                agg.TimestampedProb(t_pre, 0.005),
                agg.TimestampedProb(t_live_out, 0.005),
                agg.TimestampedProb(t_live_back, 0.005),
            ],
            "espn": [
                agg.TimestampedProb(t_pre, 0.309),
            ],
            "betting": [
                agg.TimestampedProb(t_pre, 0.435),
                agg.TimestampedProb(t_live_out, 0.435),
                agg.TimestampedProb(t_live_back, 0.030),
            ],
        }
        series = agg.compute_aggregated_probability(
            sources, bucket_seconds=60, pregame_until=KICKOFF, live_blend=True
        )
        by_ts = {pt.timestamp: pt.home_probability for pt in series}
        assert by_ts[t_pre] == pytest.approx(0.309, abs=1e-6)  # pregame median kept
        assert by_ts[t_live_out] == pytest.approx(0.0075, abs=1e-6)  # books sat out
        assert 0.010 < by_ts[t_live_back] < 0.030  # books rejoined


class TestCall298ProjectionWithheldWhileBooksSitOut:
    def test_list_card_and_projected_pair_absent_exactly_while_books_sit_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        from app.utils import card_projected_pair as cpp

        class _FixedDt(datetime):
            @classmethod
            def now(cls, tz=None):
                return T0 if tz is not None else T0.replace(tzinfo=None)

        monkeypatch.setattr(cpp, "datetime", _FixedDt)

        ev_out = _real_event(_specimen_bag())
        formatted_out = events_route._format_event_with_aggregated_odds(
            ev_out, _odds_data()
        )
        co_out = formatted_out["current_odds"]
        assert co_out["projected_home_score"] is None
        assert co_out["projected_away_score"] is None
        assert co_out["spread"] == 2.5
        assert co_out["over_under"] == 21.5

        card_out = card_projection_card(
            ev_out, served_status="live", sport_key="americanfootball_nfl"
        )
        assert card_out["books_sit_out"] is True
        assert (
            event_live_projection(
                [_live_snapshot()],
                ev_out,
                served_status="live",
                sport_key="americanfootball_nfl",
            )
            is None
        )
        assert (
            card_projected_pair(
                [_live_snapshot()],
                stored_status="live",
                served_status="live",
                commence_time=KICKOFF,
                sport_key="americanfootball_nfl",
                live_boundary_at=KICKOFF,
                period="Q4",
                books_sit_out=card_out["books_sit_out"],
            )
            is None
        )

        # Books return into range -> both card pair and live_projection return!
        ev_back = _real_event(_specimen_bag(betting=0.140))
        formatted_back = events_route._format_event_with_aggregated_odds(
            ev_back, _odds_data(0.140)
        )
        assert formatted_back["current_odds"]["projected_home_score"] == 11.0
        assert formatted_back["current_odds"]["projected_away_score"] == 11.0
        live_proj = event_live_projection(
            [_live_snapshot()],
            ev_back,
            served_status="live",
            sport_key="americanfootball_nfl",
        )
        assert live_proj is not None
        assert live_proj["projected_home_score"] == 9.5

    def test_folded_sources_withhold_projected_pair_when_canonical_lacks_markets(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        ev = _real_event({"betting": _stamped(0.435, -60)})
        folded = _specimen_bag()
        formatted = events_route._format_event_with_aggregated_odds(
            ev, _odds_data(), folded_sources=folded
        )
        assert formatted["current_odds"]["projected_home_score"] is None
        assert formatted["current_odds"]["projected_away_score"] is None
        assert (
            event_live_projection(
                [_live_snapshot()],
                ev,
                served_status="live",
                sport_key="americanfootball_nfl",
                blend_view=FoldedBlendView(ev, folded),
            )
            is None
        )

    def test_withhold_live_projected_score_helper_and_attach_guard(self) -> None:
        co = {
            "home_probability": 0.0075,
            "projected_home_score": 11.0,
            "projected_away_score": 11.0,
            LIVE_PROJECTION_KEY: {"projected_home_score": 10.0, "projected_away_score": 11.5},
        }
        withhold_live_projected_score(co)
        assert co["projected_home_score"] is None
        assert co["projected_away_score"] is None
        assert LIVE_PROJECTION_KEY not in co
        attach_card_projected_pair(
            co, {"projected_home_score": 12.0, "projected_away_score": 13.0}
        )
        assert co["projected_home_score"] is None
        assert co["projected_away_score"] is None

    @pytest.mark.asyncio
    async def test_history_route_suppresses_sportsbook_projected_final_while_books_sit_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        from app.routes import events as ev_mod
        from app.utils import live_line_clock as llc

        class _FixedDt(datetime):
            @classmethod
            def now(cls, tz=None):
                return T0 if tz is not None else T0.replace(tzinfo=None)

        monkeypatch.setattr(ev_mod, "datetime", _FixedDt)
        monkeypatch.setattr(llc, "projected_final_blend_enabled", lambda: False, raising=False)

        snap = _live_snapshot()
        ev_out = _real_event(_specimen_bag())

        class _Result:
            def __init__(self, rows):
                self._rows = list(rows)

            def scalars(self):
                return self

            def all(self):
                return list(self._rows)

            def first(self):
                return self._rows[0] if self._rows else None

            def scalar(self):
                return self._rows[0] if self._rows else None

            def scalar_one_or_none(self):
                return self._rows[0] if self._rows else None

        class _Session:
            def __init__(self, ev):
                self._ev = ev

            async def execute(self, statement, *_a, **_kw):
                sql = str(statement)
                if is_series_fold(sql):
                    return _Result([fold_row(self._ev)])
                if is_blend_fold(sql):
                    return _Result([blend_fold_row(self._ev)])
                if "FROM events" in sql:
                    return _Result([self._ev])
                if "FROM odds_snapshots" in sql:
                    return _Result([snap])
                return _Result([])

        payload_out = await events_route.get_event_odds_history(
            event_id=ev_out.id,
            hours=720,
            response=MagicMock(headers={}),
            db=_Session(ev_out),
        )
        assert payload_out["pm_spread_data"]["projected_final"] is None

        ev_back = _real_event(_specimen_bag(betting=0.140))
        payload_back = await events_route.get_event_odds_history(
            event_id=ev_back.id,
            hours=720,
            response=MagicMock(headers={}),
            db=_Session(ev_back),
        )
        proj_back = payload_back["pm_spread_data"]["projected_final"]
        assert proj_back is not None
        assert proj_back["spread_source"] == "sportsbook"

    @pytest.mark.asyncio
    async def test_history_route_keeps_extended_live_edge_observation_age_for_consensus(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        t_live = T0 + timedelta(seconds=25)  # 04:19:25: pin appends after 04:19:00 bucket
        _patch_now(monkeypatch, t_live)
        from app.routes import events as ev_mod
        from app.utils import live_line_clock as llc

        class _FixedDt(datetime):
            @classmethod
            def now(cls, tz=None):
                return t_live if tz is not None else t_live.replace(tzinfo=None)

        monkeypatch.setattr(ev_mod, "datetime", _FixedDt)
        monkeypatch.setattr(llc, "projected_final_blend_enabled", lambda: False, raising=False)

        # Both markets last updated >120s before fresher espn/betting, and 5 min old
        # at t_live. Extending both to t_live must preserve each source's real
        # observation time so neither the 04:19 chart minute nor any other bucket
        # draws 0.75%, and the right edge equals the page (~17.89%).
        sources = {
            "kalshi": {"value": 0.010, "updated_at": (t_live - timedelta(seconds=300)).isoformat()},
            "polymarket": {"value": 0.005, "updated_at": (t_live - timedelta(seconds=445)).isoformat()},
            "betting": _stamped(0.435, -60),
            "espn": _stamped(0.309, -26),
            "stat_model": _stamped(0.244, -26),
        }
        ev = _real_event(sources)
        formatted = events_route._format_event_with_aggregated_odds(ev, _odds_data(0.435))
        hero_prob = formatted["current_odds"]["home_probability"]
        assert hero_prob == pytest.approx(0.178913, abs=0.002)

        odds_snaps = [
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="fanduel",
                captured_at=T0 - timedelta(seconds=420),
                valid_until=T0 - timedelta(seconds=420),
                home_moneyline=130,
                away_moneyline=-150,
                home_win_probability=0.435,
                away_win_probability=0.565,
                home_spread=1.5,
                over_under=20.5,
                projected_home_score=9.5,
                projected_away_score=11.0,
            ),
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="fanduel",
                captured_at=T0 - timedelta(seconds=60),
                valid_until=T0 - timedelta(seconds=60),
                home_moneyline=130,
                away_moneyline=-150,
                home_win_probability=0.435,
                away_win_probability=0.565,
                home_spread=1.5,
                over_under=20.5,
                projected_home_score=9.5,
                projected_away_score=11.0,
            ),
            OddsSnapshot(
                event_id=ev.id,
                bookmaker="draftkings",
                captured_at=T0 - timedelta(seconds=30),
                valid_until=T0 - timedelta(seconds=30),
                home_moneyline=130,
                away_moneyline=-150,
                home_win_probability=0.435,
                away_win_probability=0.565,
                home_spread=1.5,
                over_under=20.5,
                projected_home_score=9.5,
                projected_away_score=11.0,
            ),
        ]
        wp_snaps = [
            WinProbSnapshot(
                event_id=ev.id,
                source="polymarket",
                captured_at=t_live - timedelta(seconds=445),
                home_win_probability=0.005,
                away_win_probability=0.995,
            ),
            WinProbSnapshot(
                event_id=ev.id,
                source="espn",
                captured_at=T0 - timedelta(seconds=420),
                home_win_probability=0.309,
                away_win_probability=0.691,
            ),
            WinProbSnapshot(
                event_id=ev.id,
                source="stat_model",
                captured_at=T0 - timedelta(seconds=420),
                home_win_probability=0.244,
                away_win_probability=0.756,
            ),
            WinProbSnapshot(
                event_id=ev.id,
                source="kalshi",
                captured_at=t_live - timedelta(seconds=300),
                home_win_probability=0.010,
                away_win_probability=0.990,
            ),
            WinProbSnapshot(
                event_id=ev.id,
                source="espn",
                captured_at=T0 - timedelta(seconds=26),
                home_win_probability=0.309,
                away_win_probability=0.691,
            ),
            WinProbSnapshot(
                event_id=ev.id,
                source="stat_model",
                captured_at=T0 - timedelta(seconds=26),
                home_win_probability=0.244,
                away_win_probability=0.756,
            ),
        ]

        class _Result:
            def __init__(self, rows):
                self._rows = list(rows)

            def scalars(self):
                return self

            def all(self):
                return list(self._rows)

            def first(self):
                return self._rows[0] if self._rows else None

            def scalar(self):
                return self._rows[0] if self._rows else None

            def scalar_one_or_none(self):
                return self._rows[0] if self._rows else None

        class _Session:
            async def execute(self, statement, *_a, **_kw):
                sql = str(statement)
                if is_series_fold(sql):
                    return _Result([fold_row(ev)])
                if is_blend_fold(sql):
                    return _Result([blend_fold_row(ev)])
                if "FROM events" in sql:
                    return _Result([ev])
                if "FROM odds_snapshots" in sql:
                    return _Result(odds_snaps)
                if "FROM win_prob_snapshots" in sql:
                    return _Result(wp_snaps)
                return _Result([])

        payload = await events_route.get_event_odds_history(
            event_id=ev.id,
            hours=720,
            response=MagicMock(headers={}),
            db=_Session(),
        )
        assert payload["win_prob_history"]["kalshi"][-1]["live_edge"] is True
        assert payload["aggregate_line"]
        # Neither the synthetic 04:19 chart minute nor any bucket draws 0.75%, and
        # the right-edge pin at 04:19:25 equals the page's hero probability.
        assert all(pt["home_probability"] > 0.15 for pt in payload["aggregate_line"])
        synthetic_minute = [
            pt for pt in payload["aggregate_line"]
            if pt["timestamp"].startswith("2026-12-11T04:19:00")
        ]
        assert len(synthetic_minute) == 1
        assert synthetic_minute[0]["home_probability"] == pytest.approx(hero_prob, abs=0.002)
        assert payload["aggregate_line"][-1]["home_probability"] == pytest.approx(
            hero_prob, abs=0.002
        )

    @pytest.mark.asyncio
    async def test_history_route_evaluates_folded_blend_before_withholding_sportsbook_pair(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_now(monkeypatch, T0)
        from app.routes import events as ev_mod
        from app.utils import live_line_clock as llc

        class _FixedDt(datetime):
            @classmethod
            def now(cls, tz=None):
                return T0 if tz is not None else T0.replace(tzinfo=None)

        monkeypatch.setattr(ev_mod, "datetime", _FixedDt)
        monkeypatch.setattr(llc, "projected_final_blend_enabled", lambda: False, raising=False)

        # Canonical row alone has only stale betting + markets at -200s/-203s, so raw
        # evaluation sits sportsbooks out. A folded twin holds fresh espn at T0 (0s),
        # putting markets 200s behind the freshest folded source so folded blend keeps books.
        ev_canon = _real_event(
            {
                "kalshi": _stamped(0.010, -200),
                "polymarket": _stamped(0.005, -203),
                "betting": _stamped(0.435, -260),
            }
        )
        ev_twin = _real_event({"espn": _stamped(0.309, 0)})
        ev_twin.id = 990002

        assert agg.sportsbooks_sitting_out_live_blend(ev_canon, "live") is True

        snap = OddsSnapshot(
            event_id=ev_canon.id,
            bookmaker="fanduel",
            captured_at=T0 - timedelta(seconds=260),
            valid_until=T0 - timedelta(seconds=260),
            home_moneyline=130,
            away_moneyline=-150,
            home_win_probability=0.435,
            away_win_probability=0.565,
            home_spread=1.5,
            over_under=20.5,
            projected_home_score=9.5,
            projected_away_score=11.0,
        )

        class _Result:
            def __init__(self, rows):
                self._rows = list(rows)

            def scalars(self):
                return self

            def all(self):
                return list(self._rows)

            def first(self):
                return self._rows[0] if self._rows else None

            def scalar(self):
                return self._rows[0] if self._rows else None

            def scalar_one_or_none(self):
                return self._rows[0] if self._rows else None

        class _Session:
            async def execute(self, statement, *_a, **_kw):
                sql = str(statement)
                if is_series_fold(sql):
                    return _Result([fold_row(ev_canon), fold_row(ev_twin)])
                if is_blend_fold(sql):
                    return _Result([blend_fold_row(ev_canon), blend_fold_row(ev_twin)])
                if "FROM events" in sql:
                    return _Result([ev_canon])
                if "FROM odds_snapshots" in sql:
                    return _Result([snap])
                return _Result([])

        payload = await events_route.get_event_odds_history(
            event_id=ev_canon.id,
            hours=720,
            response=MagicMock(headers={}),
            db=_Session(),
        )
        proj = payload["pm_spread_data"]["projected_final"]
        assert proj is not None
        assert proj["spread_source"] == "sportsbook"

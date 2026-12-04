"""#14525 APNs projected final contract: wire safety, card parity, lifecycle guards, payload size."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import types

import pytest

from app.services.activitykit_observation import decode_snapshot, encode_snapshot
from app.utils.activitykit_payload import (
    ActivityKitPayloadError,
    GameActivitySnapshot,
    MAX_PAYLOAD_BYTES,
    build_activitykit_update,
)
from app.utils.activitykit_projection import project_activitykit_snapshot
from app.utils.card_projected_pair import card_projected_pair


SENT = datetime(2026, 10, 5, 12, 0, tzinfo=timezone.utc)
COMMENCE_PAST = SENT - timedelta(hours=1)
COMMENCE_FUTURE = SENT + timedelta(hours=2)
COMMENCE_LIVE_START = datetime(2026, 10, 5, 11, 0, tzinfo=timezone.utc)
EARLIEST_CONFIRMED = datetime(2026, 10, 5, 11, 18, tzinfo=timezone.utc)
LATEST_CAPTURED = datetime(2026, 10, 5, 11, 55, tzinfo=timezone.utc)


def _detail(**changes):
    base = {
        "id": 1452501,
        "home_team": "Boston Celtics",
        "away_team": "Indiana Pacers",
        "status": "live",
        "sport": "basketball_nba",
        "commence_time": COMMENCE_PAST.isoformat(),
        "home_score": 96,
        "away_score": 88,
        "score_source": "espn",
        "score_observed_at": (SENT - timedelta(seconds=20)).isoformat(),
        "hero_probability": 0.66,
        "hero_probability_away": 0.34,
        "hero_probability_source": "blend",
        "hero_probability_observed_at": (SENT - timedelta(seconds=15)).isoformat(),
        "espn": {"period": "Q3"},
        "home_team_data": {"abbreviation": "BOS", "primary_color": "#007A33"},
        "away_team_data": {
            "abbreviation": "IND",
            "primary_color": "#002D62",
            "secondary_color": "#FDBB30",
        },
        "prematch_odds": {
            "home_probability": 0.64,
            "away_probability": 0.36,
            "rendered_percents": [36, 64],
        },
        "current_odds": {
            "home_probability": 0.66,
            "away_probability": 0.34,
            "live_projection": {
                "projected_home_score": 117.6,
                "projected_away_score": 112.4,
                "kind": "in_play",
                "boundary": "commence_time",
                "boundary_at": COMMENCE_PAST.isoformat(),
                "earliest_confirmed_at": EARLIEST_CONFIRMED.isoformat(),
                "latest_captured_at": LATEST_CAPTURED.isoformat(),
                "source": "sportsbooks",
                "basis": "consensus_spread_total",
                "bookmaker_count": 15,
                "unit": "points",
                "period": "full_game",
            },
        },
    }
    base.update(changes)
    return base


def _decode_contract_9f6a4f74(wire_snapshot: dict) -> dict:
    """Exact mirror of build 5996 (commit 9f6a4f74) GameActivitySnapshot.init(from:).

    Reads only the CodingKeys present in 9f6a4f74, enforcing its guard checks and
    cleanProjection(home:away:label:lifecycle:) contract so any payload emitted
    by the server is proven decodable on already-shipped 1.0.8 phones.
    """
    lifecycle = wire_snapshot["lifecycle"]
    assert lifecycle in {"scheduled", "live", "suspended", "final", "closed", "unknown"}
    event_id = wire_snapshot["eventID"]
    home_team = wire_snapshot["homeTeam"]
    away_team = wire_snapshot["awayTeam"]
    assert type(event_id) is int and event_id > 0
    assert isinstance(home_team, str) and home_team.strip()
    assert isinstance(away_team, str) and away_team.strip()

    home_pct = wire_snapshot.get("homeRenderedPercent")
    prob_obs = wire_snapshot.get("probabilityObservedAt")
    has_forecast = lifecycle in {"live", "scheduled"}
    if home_pct is not None:
        assert type(home_pct) is int and 0 <= home_pct <= 100 and has_forecast
    assert prob_obs is None or home_pct is not None

    proj_home = wire_snapshot.get("projectedHomeScore")
    proj_away = wire_snapshot.get("projectedAwayScore")
    proj_label = wire_snapshot.get("projectionLabel")

    # 9f6a4f74 cleanProjection: keeps (home, away, label) only when lifecycle == .live;
    # on .scheduled or any other lifecycle, cleanProjection returns nil without failing decode.
    if (
        lifecycle == "live"
        and type(proj_home) is int
        and type(proj_away) is int
        and proj_home >= 0
        and proj_away >= 0
        and isinstance(proj_label, str)
        and 1 <= len(proj_label.strip()) <= 40
    ):
        kept_projection = (proj_home, proj_away, proj_label.strip())
    else:
        kept_projection = None

    return {
        "eventID": event_id,
        "lifecycle": lifecycle,
        "projection": kept_projection,
    }


def test_build_5996_decodes_updated_live_and_scheduled_pushes_cleanly():
    live_snap = project_activitykit_snapshot(_detail())
    live_push = build_activitykit_update(live_snap, sent_at=SENT)
    live_wire = json.loads(live_push.body)["aps"]["content-state"]["snapshot"]

    assert live_wire["projectedHomeScore"] == 118
    assert live_wire["projectedAwayScore"] == 112
    assert live_wire["projectionLabel"] == "Projected final"
    decoded_live = _decode_contract_9f6a4f74(live_wire)
    assert decoded_live["projection"] == (118, 112, "Projected final")

    scheduled_snap = project_activitykit_snapshot(
        _detail(
            status="scheduled",
            commence_time=COMMENCE_FUTURE.isoformat(),
            home_score=None,
            away_score=None,
            score_source=None,
            score_observed_at=None,
            espn=None,
            current_odds={
                "home_probability": 0.64,
                "away_probability": 0.36,
                "projected_home_score": 117.4,
                "projected_away_score": 109.2,
            },
        )
    )
    sched_push = build_activitykit_update(scheduled_snap, sent_at=SENT)
    sched_wire = json.loads(sched_push.body)["aps"]["content-state"]["snapshot"]
    assert sched_wire["projectedHomeScore"] == 117
    assert sched_wire["projectedAwayScore"] == 109
    assert sched_wire["projectionLabel"] == "Projected final"
    # On build 5996 (9f6a4f74), scheduled update decodes cleanly with nil projection;
    # on 1.0.9+ (#14543), cleanProjection keeps both scheduled and live.
    decoded_sched = _decode_contract_9f6a4f74(sched_wire)
    assert decoded_sched["eventID"] == 1452501
    assert decoded_sched["projection"] is None


def test_persisted_observation_decode_supports_legacy_and_projected_rows():
    live_snap = project_activitykit_snapshot(_detail())
    encoded_new = encode_snapshot(live_snap)
    assert decode_snapshot(encoded_new) == live_snap

    encoded_legacy = {
        "schema": 1,
        "snapshot": {
            key: value
            for key, value in encoded_new["snapshot"].items()
            if key
            not in ("projected_home_score", "projected_away_score", "projection_label")
        },
    }
    decoded_legacy = decode_snapshot(encoded_legacy)
    assert decoded_legacy.projected_home_score is None
    assert decoded_legacy.projected_away_score is None
    assert decoded_legacy.projection_label is None


def test_card_projected_pair_and_activitykit_snapshot_parity_before_and_during_live():
    book_rows_pre = [
        types.SimpleNamespace(
            bookmaker="draftkings",
            home_spread=-7.5,
            over_under=226.5,
            projected_home_score=117.0,
            projected_away_score=109.5,
            home_probability=0.64,
            away_probability=0.36,
            captured_at=COMMENCE_FUTURE - timedelta(minutes=20),
            valid_until=COMMENCE_FUTURE - timedelta(minutes=15),
        ),
        types.SimpleNamespace(
            bookmaker="fanduel",
            home_spread=-8.5,
            over_under=227.5,
            projected_home_score=118.0,
            projected_away_score=109.5,
            home_probability=0.65,
            away_probability=0.35,
            captured_at=COMMENCE_FUTURE - timedelta(minutes=10),
            valid_until=COMMENCE_FUTURE - timedelta(minutes=5),
        ),
    ]
    pre_card = card_projected_pair(
        book_rows_pre,
        stored_status="scheduled",
        served_status="scheduled",
        commence_time=COMMENCE_FUTURE,
        sport_key="basketball_nba",
        live_boundary_at=None,
    )
    assert pre_card is not None
    pre_snap = project_activitykit_snapshot(
        _detail(
            status="scheduled",
            commence_time=COMMENCE_FUTURE.isoformat(),
            home_score=None,
            away_score=None,
            score_source=None,
            score_observed_at=None,
            espn=None,
            current_odds={
                "home_probability": 0.64,
                "away_probability": 0.36,
                **pre_card,
            },
        )
    )
    assert pre_snap.projected_home_score == 118  # 117.5 -> Swift .rounded() == 118
    assert pre_snap.projected_away_score == 110  # 109.5 -> Swift .rounded() == 110
    assert pre_snap.projection_label == "Projected final"

    book_rows_live = [
        types.SimpleNamespace(
            bookmaker="draftkings",
            home_spread=-5.5,
            over_under=230.5,
            projected_home_score=118.0,
            projected_away_score=112.5,
            home_probability=0.66,
            away_probability=0.34,
            captured_at=COMMENCE_LIVE_START + timedelta(minutes=25),
            valid_until=COMMENCE_LIVE_START + timedelta(minutes=30),
        )
    ]
    live_card = card_projected_pair(
        book_rows_live,
        stored_status="live",
        served_status="live",
        commence_time=COMMENCE_LIVE_START,
        sport_key="basketball_nba",
        live_boundary_at=COMMENCE_LIVE_START,
    )
    assert live_card is not None and "live_projection" in live_card
    live_snap = project_activitykit_snapshot(
        _detail(
            commence_time=COMMENCE_LIVE_START.isoformat(),
            current_odds={
                "home_probability": 0.66,
                "away_probability": 0.34,
                **live_card,
            },
        )
    )
    assert live_snap.projected_home_score == 118
    assert live_snap.projected_away_score == 113  # 112.5 -> Swift .rounded() == 113
    assert live_snap.projection_label == "Projected final"


def test_live_omits_bare_projected_scores_and_rejects_pregame_label():
    bare_only = project_activitykit_snapshot(
        _detail(
            current_odds={
                "home_probability": 0.66,
                "away_probability": 0.34,
                "projected_home_score": 118.0,
                "projected_away_score": 110.0,
            }
        )
    )
    assert bare_only.projected_home_score is None
    assert bare_only.projected_away_score is None
    assert bare_only.projection_label is None

    for bad_label in (
        "Pregame projection",
        "Pregame projection (90 min)",
        "Projection before scheduled start",
    ):
        with pytest.raises(ActivityKitPayloadError):
            GameActivitySnapshot(
                event_id=1452501,
                home_team="Boston Celtics",
                away_team="Indiana Pacers",
                lifecycle="live",
                home_score=96,
                away_score=88,
                projected_home_score=118,
                projected_away_score=110,
                projection_label=bad_label,
            )


def test_final_closed_and_suspended_never_carry_projection_or_conflicting_chance():
    final_snap = project_activitykit_snapshot(
        _detail(
            status="completed",
            hero_settled_result="home",
            home_score=112,
            away_score=104,
        )
    )
    assert final_snap.lifecycle == "final"
    assert final_snap.projected_home_score is None
    assert final_snap.projected_away_score is None
    assert final_snap.projection_label is None

    for lifecycle in ("final", "closed", "suspended", "unknown"):
        with pytest.raises(ActivityKitPayloadError):
            GameActivitySnapshot(
                event_id=1452501,
                home_team="Boston Celtics",
                away_team="Indiana Pacers",
                lifecycle=lifecycle,
                projected_home_score=118,
                projected_away_score=112,
                projection_label="Projected final",
            )

    # Chance favours home (64% > 36%), so projected_away > projected_home conflicts -> withheld.
    conflicting = project_activitykit_snapshot(
        _detail(
            status="scheduled",
            commence_time=COMMENCE_FUTURE.isoformat(),
            home_score=None,
            away_score=None,
            score_source=None,
            score_observed_at=None,
            espn=None,
            current_odds={
                "home_probability": 0.64,
                "away_probability": 0.36,
                "projected_home_score": 109.0,
                "projected_away_score": 117.0,
            },
        )
    )
    assert conflicting.projected_home_score is None


def test_soccer_regulation_uses_90_min_label_and_withholds_beyond_regulation():
    soccer_live = _detail(
        sport="soccer_epl",
        espn={"period": "67'"},
        home_score=1,
        away_score=1,
        hero_probability=0.58,
        hero_probability_away=None,
        current_odds={
            "home_probability": 0.58,
            "live_projection": {
                "projected_home_score": 2.1,
                "projected_away_score": 1.3,
                "kind": "in_play",
                "boundary": "commence_time",
                "boundary_at": COMMENCE_PAST.isoformat(),
                "earliest_confirmed_at": EARLIEST_CONFIRMED.isoformat(),
                "latest_captured_at": LATEST_CAPTURED.isoformat(),
                "source": "sportsbooks",
                "basis": "consensus_spread_total",
                "bookmaker_count": 8,
                "unit": "goals",
                "period": "regulation",
            },
        },
    )
    snap = project_activitykit_snapshot(soccer_live)
    assert snap.projected_home_score == 2
    assert snap.projected_away_score == 1
    assert snap.projection_label == "Projected final (90 min)"

    et_snap = project_activitykit_snapshot({**soccer_live, "espn": {"period": "95'"}})
    assert et_snap.projected_home_score is None


def test_payload_bytes_before_and_after_projection_stay_well_under_apns_limit():
    base_live = project_activitykit_snapshot(_detail())
    without_projection = replace(
        base_live,
        projected_home_score=None,
        projected_away_score=None,
        projection_label=None,
    )
    before_bytes = len(build_activitykit_update(without_projection, sent_at=SENT).body)
    after_bytes = len(build_activitykit_update(base_live, sent_at=SENT).body)
    assert after_bytes > before_bytes
    assert after_bytes - before_bytes < 100
    assert after_bytes < MAX_PAYLOAD_BYTES

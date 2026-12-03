"""#14184 — source-reported resumable stoppage words pass through on every surface.

Covers both directions on every surface named in #14184:
1. ``game_state`` helpers + ``normalize_live_game_state`` (exact + comma-prefixed baseball).
2. ``GET /api/feed`` (``format_event_data``).
3. ``GET /api/events`` & ``/api/events/{id}`` (``_format_event``).
4. ``GET /api/teams/{id}`` (``_format_event_brief``) and search typeahead (``_typeahead_stoppage``).
5. Live Activity APNs projection (``project_activitykit_snapshot`` + ``content_state``): adds
   ``sourceStoppage`` when reported while keeping ``lifecycle == "suspended"`` unchanged and
   leaving silent rows byte-identical for 1.0.7 / 1.0.8 phones.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

import pytest

from app.models import Event, Sport, Team
from app.routes.events import _format_event, _typeahead_stoppage
from app.routes.teams import _format_event_brief
from app.utils.activitykit_payload import ActivityKitPayloadError, GameActivitySnapshot
from app.utils.activitykit_projection import project_activitykit_snapshot
from app.utils.feed_scoring import format_event_data
from app.utils.game_state import (
    _RESUMABLE_STOPPAGE_WORDS,
    normalize_live_game_state,
    resumable_stoppage_label,
    served_stoppage_label,
)

NOW = datetime(2026, 6, 15, 19, 0, tzinfo=timezone.utc)
_FRONTEND_LABELS = (
    Path(__file__).resolve().parents[2] / "frontend" / "lib" / "gameTimeLabel.ts"
)

RESUMABLE_SAMPLES = [
    ("Suspended", "Suspended"),
    ("Play Suspended", "Play Suspended"),
    ("Suspended - Weather", "Suspended - Weather"),
    ("Suspended - Rain", "Suspended - Rain"),
    ("Suspended - Darkness", "Suspended - Darkness"),
    ("Interrupted", "Interrupted"),
    ("Rain Delay", "Rain Delay"),
    ("Weather Delay", "Weather Delay"),
    ("Lightning Delay", "Lightning Delay"),
    ("Delayed", "Delayed"),
    ("Stumps", "Stumps"),
    ("Rain Delay, Top 5th", "Rain Delay"),
    ("Delayed, Top 8th", "Delayed"),
    ("  rain delay, top 1st ", "Rain Delay"),
]

CALLED_OFF_SAMPLES = [
    ("Postponed", "Postponed"),
    ("Canceled", "Canceled"),
    ("cancelled", "Canceled"),
]

NON_STOPPAGE_SAMPLES = [
    None,
    "",
    "   ",
    "2nd Half",
    "Top 5th",
    "3rd Period",
    "Q3",
    "Halftime",
    "2nd Set",
    "Final",
    "Scheduled",
]


def _make_event(*, sport_key: str, status: str, period: str | None, clock: str | None = "0:00") -> Event:
    sport = Sport(id=1, key=sport_key, name=sport_key)
    return Event(
        id=99001,
        sport_id=1,
        sport=sport,
        home_team_id=1,
        away_team_id=2,
        home_team_name="Home Team",
        away_team_name="Away Team",
        commence_time=NOW - timedelta(hours=1),
        status=status,
        home_score=1 if status == "live" else None,
        away_score=0 if status == "live" else None,
        period=period,
        game_clock=clock,
    )


def _feed_card(*, sport_key: str, status: str, period: str | None, clock: str | None = "0:00") -> dict:
    return format_event_data(
        event_id=99001,
        external_id="ext-99001",
        sport_key=sport_key,
        sport_name=sport_key,
        home_team="Home Team",
        away_team="Away Team",
        commence_time=NOW - timedelta(hours=1),
        status=status,
        home_score=None,
        away_score=None,
        current_home_prob=0.55,
        current_away_prob=0.45,
        opening_home_prob=0.5,
        opening_away_prob=0.5,
        opening_favorite="home",
        win_probability_sources=None,
        prob_source="betting",
        game_clock=clock,
        period=period,
        broadcast_info=None,
        highlight_label=None,
        raw_ei=50.0,
        inline_tags=[],
        ended_at=None,
    )


def test_resumable_allowlist_matches_frontend_labels():
    src = _FRONTEND_LABELS.read_text()
    paused_block = re.search(r"const AUTHORITY_PAUSED_WORDS = new Set\(\[(.*?)\]\);", src, re.S)
    delay_block = re.search(r"const AUTHORITY_DELAY_WORDS[^{]*\{(.*?)\};", src, re.S)
    assert paused_block and delay_block
    paused_keys = set(re.findall(r'"([^"]+)"', paused_block.group(1)))
    delay_keys = {
        (m.group(1) or m.group(2)): m.group(3)
        for m in re.finditer(r'(?:"([^"]+)"|(\w+)):\s*"([^"]+)"', delay_block.group(1))
    }
    assert set(_RESUMABLE_STOPPAGE_WORDS.keys()) == paused_keys | set(delay_keys.keys())
    for k, expected in delay_keys.items():
        assert _RESUMABLE_STOPPAGE_WORDS[k] == expected


@pytest.mark.parametrize(("raw", "expected"), RESUMABLE_SAMPLES + CALLED_OFF_SAMPLES)
@pytest.mark.parametrize("sport_key", ["baseball_mlb", "tennis_atp", "cricket_test_match"])
def test_events_surfaces_serve_stoppage_word_on_suspended_rows(sport_key, raw, expected):
    assert served_stoppage_label(raw) == expected
    assert normalize_live_game_state(sport_key, raw, "0:00", status="suspended") == (
        expected,
        None,
    )

    payload = _format_event(_make_event(sport_key=sport_key, status="suspended", period=raw))
    assert payload["espn"]["period"] == expected
    assert "game_clock" not in payload["espn"]


@pytest.mark.parametrize("raw", NON_STOPPAGE_SAMPLES)
@pytest.mark.parametrize("sport_key", ["baseball_mlb", "icehockey_nhl", "tennis_atp"])
def test_events_surfaces_strip_non_stoppage_words_on_suspended_rows(sport_key, raw):
    assert resumable_stoppage_label(raw) is None
    assert normalize_live_game_state(sport_key, raw, "12:00", status="suspended") == (
        None,
        None,
    )

    payload = _format_event(_make_event(sport_key=sport_key, status="suspended", period=raw))
    assert "period" not in payload.get("espn", {})
    assert "game_clock" not in payload.get("espn", {})


def test_live_baseball_preserves_resumable_stoppage_while_live_play_periods_stay_normal():
    assert normalize_live_game_state("baseball_mlb", "Rain Delay, Top 5th", "0:00", status="live") == (
        "Rain Delay",
        None,
    )
    assert normalize_live_game_state("baseball_mlb", "Top 5th", "0:00", status="live") == (
        "Top 5th",
        None,
    )
    assert normalize_live_game_state("basketball_nba", "2nd Half", "4:12", status="live") == (
        "2nd Half",
        "4:12",
    )


@pytest.mark.parametrize(("raw", "expected"), RESUMABLE_SAMPLES + CALLED_OFF_SAMPLES)
def test_feed_forwards_stoppage_words_on_suspended_rows(raw, expected):
    card = _feed_card(sport_key="tennis_atp", status="suspended", period=raw)
    assert card["espn"] == {"period": expected}


@pytest.mark.parametrize("raw", NON_STOPPAGE_SAMPLES)
def test_feed_omits_espn_block_on_silent_or_live_period_suspended_rows(raw):
    card = _feed_card(sport_key="soccer_epl", status="suspended", period=raw)
    assert "espn" not in card


@pytest.mark.parametrize(("raw", "expected"), RESUMABLE_SAMPLES + CALLED_OFF_SAMPLES)
def test_team_brief_and_typeahead_forward_stoppage_words_on_suspended_rows(raw, expected):
    team = Team(id=1, name="Home Team")
    brief = _format_event_brief(
        _make_event(sport_key="tennis_atp", status="suspended", period=raw),
        team,
    )
    assert brief["stoppage"] == expected
    assert _typeahead_stoppage("suspended", raw) == {"stoppage": expected}


@pytest.mark.parametrize("raw", NON_STOPPAGE_SAMPLES)
def test_team_brief_and_typeahead_omit_non_stoppage_words_on_suspended_rows(raw):
    team = Team(id=1, name="Home Team")
    brief = _format_event_brief(
        _make_event(sport_key="icehockey_nhl", status="suspended", period=raw),
        team,
    )
    assert brief["stoppage"] is None
    assert _typeahead_stoppage("suspended", raw) == {}


def test_team_brief_and_typeahead_omit_stoppage_when_not_suspended():
    team = Team(id=1, name="Home Team")
    brief = _format_event_brief(
        _make_event(sport_key="baseball_mlb", status="live", period="Rain Delay"),
        team,
    )
    assert brief["stoppage"] is None
    assert _typeahead_stoppage("live", "Rain Delay") == {}
    assert _typeahead_stoppage("completed", "Postponed") == {}


@pytest.mark.parametrize(("raw", "expected"), RESUMABLE_SAMPLES + CALLED_OFF_SAMPLES)
def test_activitykit_projection_adds_source_stoppage_without_changing_lifecycle(raw, expected):
    detail = {
        "id": 99001,
        "home_team": "Home Team",
        "away_team": "Away Team",
        "status": "suspended",
        "sport": "tennis_atp",
        "espn": {"period": raw},
    }
    snap = project_activitykit_snapshot(detail)
    assert snap.lifecycle == "suspended"
    assert snap.source_stoppage == expected
    assert snap.period_label == expected

    encoded = snap.content_state()["snapshot"]
    assert encoded["lifecycle"] == "suspended"
    assert encoded["sourceStoppage"] == expected
    assert encoded["periodLabel"] == expected


@pytest.mark.parametrize("raw", NON_STOPPAGE_SAMPLES)
def test_activitykit_projection_keeps_silent_and_stale_suspended_rows_byte_identical(raw):
    detail: dict = {
        "id": 99001,
        "home_team": "Home Team",
        "away_team": "Away Team",
        "status": "suspended",
        "sport": "icehockey_nhl",
    }
    if raw is not None:
        detail["espn"] = {"period": raw}
    snap = project_activitykit_snapshot(detail)
    assert snap.lifecycle == "suspended"
    assert snap.source_stoppage is None
    assert snap.period_label is None

    encoded = snap.content_state()["snapshot"]
    assert encoded == {
        "eventID": 99001,
        "homeTeam": "Home Team",
        "awayTeam": "Away Team",
        "lifecycle": "suspended",
        "sport": "icehockey_nhl",
    }


def test_activitykit_payload_rejects_source_stoppage_outside_suspended():
    with pytest.raises(ActivityKitPayloadError):
        GameActivitySnapshot(
            event_id=1,
            home_team="Home",
            away_team="Away",
            lifecycle="live",
            source_stoppage="Suspended",
        )

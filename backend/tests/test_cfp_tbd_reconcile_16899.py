"""#16899: One-sided TBD placeholder reconciliation in the unified event registry.

When a bowl or postseason event is initially ingested with one known team and one
placeholder side (e.g. ``TBD @ Utah Utes`` with ``away_team_id`` pointing at a
``TBD`` Team row), a later id-anchored schedule claim naming both real teams
(``Miami Hurricanes @ Utah Utes``) must reconcile onto that scheduled row and
refresh the replaced side's team FK — never minting a duplicate event row and
never leaving a stale ``TBD`` team FK behind (#1918).

Preserves:
- Ruling 048 (Step 3 reachable ONLY for ``schedule_derived=True`` claims)
- ``espn_participant_fill.py`` ownership of two-sided ``TBD @ TBD`` placeholders
- Orientation safety (swapped home/away never flips the known club onto TBD)
- Unique-only matching (ambiguous multi-TBD slots refuse to guess)
- Priority and placeholder-overwrite safety (TBD never overwrites a real team)
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.models import Event, ESPNSnapshot, Team
from app.services import event_registry
from app.services.espn_api import ESPNEvent, ESPNTeam
from app.services.event_registry import (
    EventClaim,
    EventIdentity,
    _sport_id_cache,
    _structured_matches,
    _update_fields_by_priority,
    find_or_create_event,
)
from app.utils.espn_helpers import (
    create_events_from_unmatched_espn,
    write_espn_win_probability,
)
from tests.test_event_registry import _FakeRegistrySession

NCAAF = "americanfootball_ncaaf"
SPORT_ID = 42
# Historical bowl kickoff so this suite has zero wall-clock sensitivity (#12252).
BOWL_KICKOFF = datetime(2025, 12, 31, 0, 30, tzinfo=timezone.utc)
TBD_TEAM_ID = 21596
UTAH_TEAM_ID = 101
MIAMI_TEAM_ID = 202


def _make_teams(*, include_miami: bool = True) -> list[Team]:
    teams = [
        Team(id=UTAH_TEAM_ID, sport_id=SPORT_ID, name="Utah Utes"),
        Team(id=TBD_TEAM_ID, sport_id=SPORT_ID, name="TBD"),
    ]
    if include_miami:
        teams.append(Team(id=MIAMI_TEAM_ID, sport_id=SPORT_ID, name="Miami Hurricanes"))
    return teams


def _make_tbd_row(
    *,
    event_id: int = 15362932,
    home: str = "Utah Utes",
    away: str = "TBD",
    home_team_id: int | None = UTAH_TEAM_ID,
    away_team_id: int | None = TBD_TEAM_ID,
    status: str = "scheduled",
    commence_time: datetime = BOWL_KICKOFF,
    source: str = "odds_api",
    espn_id: str | None = None,
    external_id: str | None = "odds-bowl-tbd",
) -> Event:
    return Event(
        id=event_id,
        sport_id=SPORT_ID,
        home_team_name=home,
        away_team_name=away,
        home_team_id=home_team_id,
        away_team_id=away_team_id,
        commence_time=commence_time,
        commence_time_source=source,
        status=status,
        espn_id=espn_id,
        external_id=external_id,
    )


def _espn_claim(
    *,
    home: str = "Utah Utes",
    away: str = "Miami Hurricanes",
    commence_time: datetime = BOWL_KICKOFF,
    espn_id: str = "401999100",
    schedule_derived: bool = True,
) -> EventIdentity:
    return EventIdentity(
        sport_key=NCAAF,
        home_team_name=home,
        away_team_name=away,
        commence_time=commence_time,
        commence_time_source="espn",
        claim=EventClaim("espn", espn_id, schedule_derived=schedule_derived),
    )


@pytest.fixture(autouse=True)
def _clear_cache():
    _sport_id_cache.clear()
    yield


class TestOneSidedPlaceholderReconciliation:
    @pytest.mark.asyncio
    async def test_reconciles_tbd_bowl_row_and_updates_team_fk(self):
        existing = _make_tbd_row()
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
            teams=_make_teams(include_miami=True),
        )

        event, was_created = await find_or_create_event(session, _espn_claim())

        assert was_created is False
        assert event is existing
        assert session.added == []
        assert existing.home_team_name == "Utah Utes"
        assert existing.away_team_name == "Miami Hurricanes"
        assert existing.home_team_id == UTAH_TEAM_ID
        assert existing.away_team_id == MIAMI_TEAM_ID
        assert existing.espn_id == "401999100"

    @pytest.mark.asyncio
    async def test_clears_stale_tbd_fk_when_new_team_row_missing(self):
        """#1918: never leave away_team_id pointing at 'TBD' after renaming."""
        existing = _make_tbd_row()
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
            teams=_make_teams(include_miami=False),
        )

        event, was_created = await find_or_create_event(session, _espn_claim())

        assert was_created is False
        assert event is existing
        assert existing.home_team_name == "Utah Utes"
        assert existing.away_team_name == "Miami Hurricanes"
        assert existing.home_team_id == UTAH_TEAM_ID
        assert existing.away_team_id is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "cand_home,cand_away,cand_hid,cand_aid,in_home,in_away,exp_hid,exp_aid",
        [
            # Candidate (Real, TBD) + swapped incoming (Miami, Utah)
            (
                "Utah Utes", "TBD", UTAH_TEAM_ID, TBD_TEAM_ID,
                "Miami Hurricanes", "Utah Utes",
                UTAH_TEAM_ID, MIAMI_TEAM_ID,
            ),
            # Candidate (TBD, Real) + normal incoming (Miami, Utah)
            (
                "TBD", "Utah Utes", TBD_TEAM_ID, UTAH_TEAM_ID,
                "Miami Hurricanes", "Utah Utes",
                MIAMI_TEAM_ID, UTAH_TEAM_ID,
            ),
            # Candidate (TBD, Real) + swapped incoming (Utah, Miami)
            (
                "TBD", "Utah Utes", TBD_TEAM_ID, UTAH_TEAM_ID,
                "Utah Utes", "Miami Hurricanes",
                MIAMI_TEAM_ID, UTAH_TEAM_ID,
            ),
        ],
    )
    async def test_swapped_and_home_placeholder_orientations_preserve_known_side(
        self,
        cand_home,
        cand_away,
        cand_hid,
        cand_aid,
        in_home,
        in_away,
        exp_hid,
        exp_aid,
    ):
        existing = _make_tbd_row(
            home=cand_home,
            away=cand_away,
            home_team_id=cand_hid,
            away_team_id=cand_aid,
        )
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
            teams=_make_teams(include_miami=True),
        )

        event, was_created = await find_or_create_event(
            session, _espn_claim(home=in_home, away=in_away)
        )

        assert was_created is False
        assert event is existing
        assert existing.home_team_id == exp_hid
        assert existing.away_team_id == exp_aid
        if exp_hid == UTAH_TEAM_ID:
            assert existing.home_team_name == "Utah Utes"
            assert existing.away_team_name == "Miami Hurricanes"
        else:
            assert existing.home_team_name == "Miami Hurricanes"
            assert existing.away_team_name == "Utah Utes"

    @pytest.mark.asyncio
    async def test_equal_priority_source_fills_one_sided_tbd(self):
        existing = _make_tbd_row(source="espn", espn_id=None, external_id=None)
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
            teams=_make_teams(include_miami=True),
        )

        event, was_created = await find_or_create_event(session, _espn_claim())

        assert was_created is False
        assert event is existing
        assert existing.home_team_name == "Utah Utes"
        assert existing.away_team_name == "Miami Hurricanes"
        assert existing.away_team_id == MIAMI_TEAM_ID

    @pytest.mark.asyncio
    async def test_watch_row_untouched_while_tbd_row_reconciles(self):
        """#16899: Texas Tech @ Utah Utes stays separate; TBD @ Utah Utes fills to Miami."""
        watch_row = Event(
            id=15359459,
            sport_id=SPORT_ID,
            home_team_name="Utah Utes",
            away_team_name="Texas Tech Red Raiders",
            home_team_id=UTAH_TEAM_ID,
            away_team_id=303,
            commence_time=BOWL_KICKOFF,
            commence_time_source="odds_api",
            status="scheduled",
            external_id="odds-watch-tt",
        )
        tbd_row = _make_tbd_row()
        session = _FakeRegistrySession(
            structured_candidates=[watch_row, tbd_row],
            sport_id=SPORT_ID,
            teams=_make_teams(include_miami=True),
        )

        event, was_created = await find_or_create_event(session, _espn_claim())

        assert was_created is False
        assert event is tbd_row
        assert tbd_row.away_team_name == "Miami Hurricanes"
        assert tbd_row.away_team_id == MIAMI_TEAM_ID
        assert watch_row.away_team_name == "Texas Tech Red Raiders"
        assert watch_row.away_team_id == 303
        assert watch_row.espn_id is None


class TestSafetyFences:
    def test_higher_priority_tbd_never_overwrites_real_team(self):
        existing = Event(
            id=15359458,
            sport_id=SPORT_ID,
            home_team_name="Utah Utes",
            away_team_name="Miami Hurricanes",
            commence_time=BOWL_KICKOFF,
            commence_time_source="odds_api",
            status="scheduled",
        )
        _update_fields_by_priority(
            existing, _espn_claim(home="Utah Utes", away="TBD")
        )
        assert existing.home_team_name == "Utah Utes"
        assert existing.away_team_name == "Miami Hurricanes"

    @pytest.mark.asyncio
    async def test_incoming_tbd_does_not_match_existing_named_row(self):
        existing = Event(
            id=15359458,
            sport_id=SPORT_ID,
            home_team_name="Utah Utes",
            away_team_name="Miami Hurricanes",
            commence_time=BOWL_KICKOFF,
            commence_time_source="odds_api",
            status="scheduled",
        )
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
        )
        matches = await _structured_matches(
            session,
            SPORT_ID,
            "Utah Utes",
            "TBD",
            BOWL_KICKOFF,
            claim=EventClaim("espn", "401999100", schedule_derived=True),
        )
        assert matches == []

    @pytest.mark.asyncio
    async def test_ambiguous_multiple_tbd_candidates_refuse_to_guess(self):
        tbd_a = _make_tbd_row(event_id=1, external_id="odds-1")
        tbd_b = _make_tbd_row(event_id=2, external_id="odds-2")
        session = _FakeRegistrySession(
            structured_candidates=[tbd_a, tbd_b],
            sport_id=SPORT_ID,
        )
        matches = await _structured_matches(
            session,
            SPORT_ID,
            "Utah Utes",
            "Miami Hurricanes",
            BOWL_KICKOFF,
            claim=EventClaim("espn", "401999100", schedule_derived=True),
        )
        assert matches == []

    @pytest.mark.asyncio
    async def test_different_day_tbd_refused(self):
        """Pairing.DIFFERENT (>12h apart within 28h window) never merges."""
        existing = _make_tbd_row(commence_time=BOWL_KICKOFF + timedelta(hours=20))
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
        )
        matches = await _structured_matches(
            session,
            SPORT_ID,
            "Utah Utes",
            "Miami Hurricanes",
            BOWL_KICKOFF,
            claim=EventClaim("espn", "401999100", schedule_derived=True),
        )
        assert matches == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", ["live", "completed", "closed"])
    async def test_non_scheduled_tbd_row_refused(self, status):
        existing = _make_tbd_row(status=status)
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
        )
        matches = await _structured_matches(
            session,
            SPORT_ID,
            "Utah Utes",
            "Miami Hurricanes",
            BOWL_KICKOFF,
            claim=EventClaim("espn", "401999100", schedule_derived=True),
        )
        assert matches == []

    @pytest.mark.asyncio
    async def test_different_provider_id_on_tbd_row_refused(self):
        existing = _make_tbd_row(espn_id="401000001")
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
        )
        matches = await _structured_matches(
            session,
            SPORT_ID,
            "Utah Utes",
            "Miami Hurricanes",
            BOWL_KICKOFF,
            claim=EventClaim("espn", "401999100", schedule_derived=True),
        )
        assert matches == []

    @pytest.mark.asyncio
    async def test_two_sided_tbd_placeholder_not_matched_here(self):
        """Two-sided TBD @ TBD stays owned by espn_participant_fill.py."""
        existing = _make_tbd_row(
            home="TBD", away="TBD", home_team_id=None, away_team_id=None
        )
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
        )
        matches = await _structured_matches(
            session,
            SPORT_ID,
            "Utah Utes",
            "Miami Hurricanes",
            BOWL_KICKOFF,
            claim=EventClaim("espn", "401999100", schedule_derived=True),
        )
        assert matches == []

    @pytest.mark.asyncio
    async def test_unanchored_claim_still_blocked_by_ruling_048(self):
        existing = _make_tbd_row()
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
            teams=_make_teams(include_miami=True),
        )
        event, was_created = await find_or_create_event(
            session, _espn_claim(schedule_derived=False)
        )
        assert was_created is True
        assert event is not existing
        assert existing.away_team_name == "TBD"
        assert existing.away_team_id == TBD_TEAM_ID

    @pytest.mark.asyncio
    async def test_exact_college_alias_match_beats_tbd_row(self):
        alias_row = Event(
            id=15359900,
            sport_id=SPORT_ID,
            home_team_name="Utah Utes",
            away_team_name="LIU Sharks",
            commence_time=BOWL_KICKOFF,
            commence_time_source="odds_api",
            status="scheduled",
            external_id="odds-liu",
        )
        tbd_row = _make_tbd_row(event_id=15359901)
        session = _FakeRegistrySession(
            structured_candidates=[tbd_row, alias_row],
            sport_id=SPORT_ID,
        )
        matches = await _structured_matches(
            session,
            SPORT_ID,
            "Utah Utes",
            "Long Island University Sharks",
            BOWL_KICKOFF,
            claim=EventClaim("espn", "401999200", schedule_derived=True),
        )
        assert [m.id for m in matches] == [alias_row.id]


def _make_espn_team(espn_id: str, display_name: str, short_name: str, abbr: str) -> ESPNTeam:
    return ESPNTeam(
        espn_id=espn_id,
        name=display_name,
        abbreviation=abbr,
        display_name=display_name,
        short_name=short_name,
        nickname=short_name,
        primary_color=None,
        secondary_color=None,
        logo_url=None,
        logo_url_dark=None,
        record=None,
    )


def _make_live_espn_event(
    *,
    home_team: ESPNTeam,
    away_team: ESPNTeam,
    kickoff: datetime,
    espn_id: str = "401999100",
    home_win_probability: float | None = 0.78,
    home_score: int = 17,
    away_score: int = 7,
) -> ESPNEvent:
    return ESPNEvent(
        espn_id=espn_id,
        name=f"{away_team.display_name} at {home_team.display_name}",
        short_name=f"{away_team.abbreviation} @ {home_team.abbreviation}",
        date=kickoff,
        status="in",
        status_detail="1st Quarter",
        period=1,
        clock="6:15",
        home_team=home_team,
        away_team=away_team,
        home_score=home_score,
        away_score=away_score,
        venue=None,
        broadcasts=[],
        home_win_probability=home_win_probability,
    )


class TestFirstLiveAttachmentOrientation:
    """#16899: first live write in create_events_from_unmatched_espn matches row sides."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "stored_home,stored_away,stored_hid,stored_aid,"
        "espn_home_name,espn_away_name,"
        "exp_row_home,exp_row_away,exp_prob,exp_home_score,exp_away_score",
        [
            # Away placeholder + swapped ESPN (provider home is Miami 78%, 17-7)
            (
                "Utah Utes", "TBD", UTAH_TEAM_ID, TBD_TEAM_ID,
                "Miami Hurricanes", "Utah Utes",
                "Utah Utes", "Miami Hurricanes", 0.22, 7, 17,
            ),
            # Away placeholder + aligned ESPN
            (
                "Utah Utes", "TBD", UTAH_TEAM_ID, TBD_TEAM_ID,
                "Utah Utes", "Miami Hurricanes",
                "Utah Utes", "Miami Hurricanes", 0.78, 17, 7,
            ),
            # Home placeholder + swapped ESPN (provider home is Utah 78%, 17-7)
            (
                "TBD", "Utah Utes", TBD_TEAM_ID, UTAH_TEAM_ID,
                "Utah Utes", "Miami Hurricanes",
                "Miami Hurricanes", "Utah Utes", 0.22, 7, 17,
            ),
            # Home placeholder + aligned ESPN
            (
                "TBD", "Utah Utes", TBD_TEAM_ID, UTAH_TEAM_ID,
                "Miami Hurricanes", "Utah Utes",
                "Miami Hurricanes", "Utah Utes", 0.78, 17, 7,
            ),
        ],
    )
    async def test_first_live_probability_and_snapshot_match_stored_orientation(
        self,
        monkeypatch,
        stored_home,
        stored_away,
        stored_hid,
        stored_aid,
        espn_home_name,
        espn_away_name,
        exp_row_home,
        exp_row_away,
        exp_prob,
        exp_home_score,
        exp_away_score,
    ):
        kickoff = datetime.now(timezone.utc) - timedelta(minutes=12)
        existing = _make_tbd_row(
            home=stored_home,
            away=stored_away,
            home_team_id=stored_hid,
            away_team_id=stored_aid,
            commence_time=kickoff,
            external_id=None,
        )
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
            teams=_make_teams(include_miami=True),
        )
        teams_by_name = {
            "Utah Utes": _make_espn_team("254", "Utah Utes", "Utah", "UTAH"),
            "Miami Hurricanes": _make_espn_team("2390", "Miami Hurricanes", "Miami", "MIA"),
        }
        ee = _make_live_espn_event(
            home_team=teams_by_name[espn_home_name],
            away_team=teams_by_name[espn_away_name],
            kickoff=kickoff,
            home_win_probability=0.78,
            home_score=17,
            away_score=7,
        )

        captured_calls = []

        async def _capture_write(
            sess, event, source, prob, *, publication_writer=None, values=None, trace_inputs=None
        ):
            captured_calls.append({
                "event": event,
                "source": source,
                "prob": prob,
                "publication_writer": publication_writer,
                "values": values,
                "witness": trace_inputs() if trace_inputs else None,
            })

        monkeypatch.setattr(
            "app.utils.nonvenue_live_push.write_nonvenue_probability", _capture_write
        )

        stats: dict = {}
        await create_events_from_unmatched_espn(session, [], [ee], NCAAF, stats)

        assert stats["espn_events_attached"] == 1
        assert stats.get("espn_events_created", 0) == 0
        assert existing.home_team_name == exp_row_home
        assert existing.away_team_name == exp_row_away

        assert len(captured_calls) == 1
        call = captured_calls[0]
        assert call["event"] is existing
        assert call["source"] == "espn"
        assert call["prob"] == pytest.approx(exp_prob)
        assert call["values"]["espn_win_prob_home"] == pytest.approx(exp_prob)
        assert call["witness"]["home_score"] == exp_home_score
        assert call["witness"]["away_score"] == exp_away_score
        assert call["witness"]["home_win_probability"] == pytest.approx(exp_prob)

        snapshots = [obj for obj in session.added if isinstance(obj, ESPNSnapshot)]
        assert len(snapshots) == 1
        snap = snapshots[0]
        assert snap.home_win_probability == pytest.approx(exp_prob)
        assert snap.away_win_probability == pytest.approx(1.0 - exp_prob)
        assert snap.home_score == exp_home_score
        assert snap.away_score == exp_away_score

    @pytest.mark.asyncio
    async def test_swapped_no_probability_snapshot_matches_stored_orientation(self, monkeypatch):
        kickoff = datetime.now(timezone.utc) - timedelta(minutes=12)
        existing = _make_tbd_row(
            home="Utah Utes",
            away="TBD",
            home_team_id=UTAH_TEAM_ID,
            away_team_id=TBD_TEAM_ID,
            commence_time=kickoff,
            external_id=None,
        )
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
            teams=_make_teams(include_miami=True),
        )
        ee = _make_live_espn_event(
            home_team=_make_espn_team("2390", "Miami Hurricanes", "Miami", "MIA"),
            away_team=_make_espn_team("254", "Utah Utes", "Utah", "UTAH"),
            kickoff=kickoff,
            home_win_probability=None,
            home_score=17,
            away_score=7,
        )

        stats: dict = {}
        await create_events_from_unmatched_espn(session, [], [ee], NCAAF, stats)

        assert stats["espn_events_attached"] == 1
        assert stats["espn_history_without_probability"] == 1
        snapshots = [obj for obj in session.added if isinstance(obj, ESPNSnapshot)]
        assert len(snapshots) == 1
        snap = snapshots[0]
        assert snap.home_win_probability is None
        assert snap.away_win_probability is None
        assert snap.home_score == 7
        assert snap.away_score == 17

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "espn_home_name,espn_away_name,provider_home_prob,"
        "exp_home_prob,exp_away_prob,exp_home_score,exp_away_score",
        [
            # Swapped: provider home (Miami) at 100%, 35-0 -> stored home (Utah) 0%, away 100%, 0-35
            ("Miami Hurricanes", "Utah Utes", 1.0, 0.0, 1.0, 0, 35),
            # Aligned: provider home (Utah) at 0%, 0-35 -> stored home (Utah) 0%, away 100%, 0-35
            ("Utah Utes", "Miami Hurricanes", 0.0, 0.0, 1.0, 0, 35),
            # Swapped: provider home (Miami) at 0%, 0-35 -> stored home (Utah) 100%, away 0%, 35-0
            ("Miami Hurricanes", "Utah Utes", 0.0, 1.0, 0.0, 35, 0),
            # Aligned: provider home (Utah) at 100%, 35-0 -> stored home (Utah) 100%, away 0%, 35-0
            ("Utah Utes", "Miami Hurricanes", 1.0, 1.0, 0.0, 35, 0),
        ],
    )
    async def test_followup_poll_preserves_exact_zero_and_hundred_percent(
        self,
        monkeypatch,
        espn_home_name,
        espn_away_name,
        provider_home_prob,
        exp_home_prob,
        exp_away_prob,
        exp_home_score,
        exp_away_score,
    ):
        """#16899: exact 0.0 home probability keeps away=1.0 on ESPNSnapshot and win_prob_snapshots."""
        kickoff = datetime.now(timezone.utc) - timedelta(minutes=12)
        existing = _make_tbd_row(
            home="Utah Utes",
            away="Miami Hurricanes",
            home_team_id=UTAH_TEAM_ID,
            away_team_id=MIAMI_TEAM_ID,
            commence_time=kickoff,
            status="live",
            espn_id="401999100",
            external_id=None,
        )
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
            teams=_make_teams(include_miami=True),
        )
        teams_by_name = {
            "Utah Utes": _make_espn_team("254", "Utah Utes", "Utah", "UTAH"),
            "Miami Hurricanes": _make_espn_team("2390", "Miami Hurricanes", "Miami", "MIA"),
        }
        provider_home_score = 35 if provider_home_prob == 1.0 else 0
        provider_away_score = 0 if provider_home_prob == 1.0 else 35
        ee = _make_live_espn_event(
            home_team=teams_by_name[espn_home_name],
            away_team=teams_by_name[espn_away_name],
            kickoff=kickoff,
            home_win_probability=provider_home_prob,
            home_score=provider_home_score,
            away_score=provider_away_score,
        )

        wp_writes = []
        wp_snaps = []

        async def _capture_write(
            sess, event, source, prob, *, publication_writer=None, values=None, trace_inputs=None
        ):
            wp_writes.append({"prob": prob, "values": values})

        async def _capture_wp_snapshot(sess, **kwargs):
            wp_snaps.append(kwargs)
            return None, False

        monkeypatch.setattr(
            "app.utils.nonvenue_live_push.write_nonvenue_probability", _capture_write
        )
        monkeypatch.setattr(
            "app.tasks.snapshots._create_or_update_win_prob_snapshot", _capture_wp_snapshot
        )

        stats: dict = {}
        changed = await write_espn_win_probability(
            session, existing, ee, "espn_id", set(), stats
        )

        assert changed is True
        assert len(wp_writes) == 1
        assert wp_writes[0]["prob"] == exp_home_prob
        assert wp_writes[0]["values"]["espn_win_prob_home"] == exp_home_prob

        snapshots = [obj for obj in session.added if isinstance(obj, ESPNSnapshot)]
        assert len(snapshots) == 1
        snap = snapshots[0]
        assert snap.home_win_probability == exp_home_prob
        assert snap.away_win_probability == exp_away_prob
        assert snap.home_score == exp_home_score
        assert snap.away_score == exp_away_score

        assert len(wp_snaps) == 1
        wp_snap = wp_snaps[0]
        assert wp_snap["home_win_probability"] == exp_home_prob
        assert wp_snap["away_win_probability"] == exp_away_prob
        assert wp_snap["game_state"]["home_score"] == exp_home_score
        assert wp_snap["game_state"]["away_score"] == exp_away_score

    @pytest.mark.asyncio
    async def test_swapped_tbd_attach_then_followup_exact_zero_end_to_end(self, monkeypatch):
        """End-to-end #16899 guard: fails if orient_espn_event_to_row OR is-not-None is reverted."""
        kickoff = datetime.now(timezone.utc) - timedelta(minutes=12)
        existing = _make_tbd_row(
            home="Utah Utes",
            away="TBD",
            home_team_id=UTAH_TEAM_ID,
            away_team_id=TBD_TEAM_ID,
            commence_time=kickoff,
            external_id=None,
        )
        session = _FakeRegistrySession(
            structured_candidates=[existing],
            sport_id=SPORT_ID,
            teams=_make_teams(include_miami=True),
        )
        # Provider reverses teams and reports its home (Miami) at 100%, 35-0.
        ee = _make_live_espn_event(
            home_team=_make_espn_team("2390", "Miami Hurricanes", "Miami", "MIA"),
            away_team=_make_espn_team("254", "Utah Utes", "Utah", "UTAH"),
            kickoff=kickoff,
            home_win_probability=1.0,
            home_score=35,
            away_score=0,
        )

        wp_writes = []
        wp_snaps = []

        async def _capture_write(
            sess, event, source, prob, *, publication_writer=None, values=None, trace_inputs=None
        ):
            wp_writes.append({"prob": prob, "values": values, "witness": trace_inputs()})

        async def _capture_wp_snapshot(sess, **kwargs):
            wp_snaps.append(kwargs)
            return None, False

        monkeypatch.setattr(
            "app.utils.nonvenue_live_push.write_nonvenue_probability", _capture_write
        )
        monkeypatch.setattr(
            "app.tasks.snapshots._create_or_update_win_prob_snapshot", _capture_wp_snapshot
        )

        # First live update attaches via event_registry and orients ee onto the row.
        stats: dict = {}
        await create_events_from_unmatched_espn(session, [], [ee], NCAAF, stats)
        assert stats["espn_events_attached"] == 1
        assert existing.home_team_name == "Utah Utes"
        assert existing.away_team_name == "Miami Hurricanes"
        assert wp_writes[0]["prob"] == 0.0
        assert wp_writes[0]["witness"]["home_score"] == 0
        assert wp_writes[0]["witness"]["away_score"] == 35

        # Follow-up poll by espn_id repeats the same reading; away must remain 1.0 (not None).
        existing.status = "live"
        changed = await write_espn_win_probability(
            session, existing, ee, "espn_id", set(), stats
        )
        assert changed is True
        snapshots = [obj for obj in session.added if isinstance(obj, ESPNSnapshot)]
        assert len(snapshots) == 2
        for snap in snapshots:
            assert snap.home_win_probability == 0.0
            assert snap.away_win_probability == 1.0
            assert snap.home_score == 0
            assert snap.away_score == 35
        assert len(wp_snaps) == 1
        assert wp_snaps[0]["home_win_probability"] == 0.0
        assert wp_snaps[0]["away_win_probability"] == 1.0
        assert wp_snaps[0]["game_state"]["home_score"] == 0
        assert wp_snaps[0]["game_state"]["away_score"] == 35

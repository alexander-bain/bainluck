"""#14879: club spelling equivalence in team_binding_invariant + ESPN orientation for team identity & log dedup."""

import logging
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services.espn_api import ESPNEvent, ESPNTeam
from app.utils import espn_helpers
from app.utils.team_binding_invariant import (
    CROSS_CLUB,
    binding_defect,
    event_team_names_equivalent,
    expand_event_team_key,
)

_FROZEN_NOW = datetime(2026, 12, 5, 19, 30, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    """Pin the process clock so dated fixtures stay calendar-safe (#12252/#14091)."""
    from app.tasks import espn_sync

    class _FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return _FROZEN_NOW if tz is not None else _FROZEN_NOW.replace(tzinfo=None)

    monkeypatch.setattr(espn_sync, "datetime", _FrozenDateTime)


class TestSameClubSpellingEquivalence14879:
    """Part 1: the three refused same-club spellings bind in both directions."""

    @pytest.mark.parametrize(
        ("name_a", "name_b"),
        [
            ("Aston Villa FC", "Aston Villa"),
            ("CF Cruz Azul", "Cruz Azul"),
            ("California-San Diego Tritons", "UC San Diego Tritons"),
            ("Paris Saint-Germain FC", "Paris Saint-Germain"),
            ("FC Bayern Munich", "Bayern Munich"),
        ],
    )
    def test_three_refused_same_club_pairs_now_bind(self, name_a: str, name_b: str):
        assert event_team_names_equivalent(name_a, name_b) is True
        assert event_team_names_equivalent(name_b, name_a) is True
        assert binding_defect(name_a, name_b, 1, 1) is None
        assert binding_defect(name_b, name_a, 1, 1) is None

    @pytest.mark.parametrize(
        ("name_a", "name_b"),
        [
            ("Aston Villa FC", "Aston Villa Women"),
            ("CF Cruz Azul", "Cruz Azul Femenil"),
            ("California-San Diego Tritons", "UC Irvine Anteaters"),
            ("California Golden Bears", "UC San Diego Tritons"),
            ("AC Milan", "Inter Milan"),
            ("Manchester United FC", "Manchester City FC"),
            ("Real Madrid CF", "Atletico Madrid"),
            ("Columbus Crew 2", "Columbus Crew"),
            ("FC Barcelona", "Barcelona B"),
            # Distinct / opposite-edge club affixes must refuse (#14879 review).
            ("Barcelona SC", "FC Barcelona"),
            ("SC Rapid", "Rapid FC"),
            ("CD Olimpia", "Olimpia SC"),
            ("FK Bodoe", "Bodoe SK"),
            ("FC Porto", "Porto FC"),
        ],
    )
    def test_near_different_clubs_still_refuse_both_directions(
        self, name_a: str, name_b: str
    ):
        assert event_team_names_equivalent(name_a, name_b) is False
        assert event_team_names_equivalent(name_b, name_a) is False
        assert binding_defect(name_a, name_b, 1, 1) == CROSS_CLUB
        assert binding_defect(name_b, name_a, 1, 1) == CROSS_CLUB

    def test_single_affix_string_does_not_collapse_to_empty(self):
        assert expand_event_team_key("FC") == "fc"
        assert event_team_names_equivalent("FC", "CF") is False


def _swapped_wncaab_pair(*, status: str = "live", event_id: int = 15358728):
    oklahoma = ESPNTeam(
        espn_id="201",
        name="Sooners",
        abbreviation="OU",
        display_name="Oklahoma Sooners",
        short_name="Oklahoma",
        nickname="Oklahoma",
        primary_color=None,
        secondary_color=None,
        logo_url=None,
        logo_url_dark=None,
        record="8-1",
        location="Oklahoma",
    )
    michigan = ESPNTeam(
        espn_id="130",
        name="Wolverines",
        abbreviation="MICH",
        display_name="Michigan Wolverines",
        short_name="Michigan",
        nickname="Michigan",
        primary_color=None,
        secondary_color=None,
        logo_url=None,
        logo_url_dark=None,
        record="9-0",
        location="Michigan",
    )
    ee = ESPNEvent(
        espn_id="401927072",
        name="Oklahoma Sooners at Michigan Wolverines",
        short_name="OU VS MICH",
        date=datetime(2026, 12, 5, 19, 30, tzinfo=timezone.utc),
        status="post" if status in ("completed", "closed") else "in",
        status_detail="Final" if status in ("completed", "closed") else "2nd Half",
        period=4 if status in ("completed", "closed") else 2,
        clock="0:00" if status in ("completed", "closed") else "5:00",
        home_team=michigan,
        away_team=oklahoma,
        home_score=105,
        away_score=70,
        venue=None,
        broadcasts=[],
        home_win_probability=0.99,
    )
    event = SimpleNamespace(
        id=event_id,
        sport_id=7,
        sport=SimpleNamespace(id=7, key="basketball_wncaab"),
        home_team_id=10,
        away_team_id=20,
        home_team_name="Oklahoma Sooners",
        away_team_name="Michigan Wolverines",
        home_team_normalized=None,
        away_team_normalized=None,
        home_team_alt_names=None,
        away_team_alt_names=None,
        status=status,
        period="2nd Half",
        game_clock="5:00",
        home_score=None,
        away_score=None,
        win_probability_sources=None,
        commence_time=datetime(2026, 12, 5, 19, 30, tzinfo=timezone.utc),
        espn_id="401927072",
    )
    return event, ee


class TestEspnOrientationLogAndTeamIdentity14879:
    """Part 2: swapped orientation does not cross-wire ESPN team identity or spam logs."""

    def test_active_swapped_game_warns_once_and_completed_never_warns(self, caplog):
        espn_helpers._LOGGED_SWAPPED_ORIENTATION_EVENTS.clear()
        live_event, live_ee = _swapped_wncaab_pair(status="live", event_id=9001001)

        with caplog.at_level(logging.WARNING, logger="app.utils.espn_helpers"):
            o1 = espn_helpers.orient_espn_event_to_row(live_event, live_ee)
            o2 = espn_helpers.orient_espn_event_to_row(live_event, live_ee)
            o3 = espn_helpers.orient_espn_event_to_row(live_event, live_ee)

        warns = [r for r in caplog.records if "ESPN orientation SWAPPED" in r.message]
        assert len(warns) == 1
        assert o1.home_team.display_name == "Oklahoma Sooners"
        assert o2.away_team.display_name == "Michigan Wolverines"
        assert o3.home_score == 70 and o3.away_score == 105
        assert o3.home_win_probability == pytest.approx(0.01)

        caplog.clear()
        done_event, done_ee = _swapped_wncaab_pair(status="completed", event_id=9001002)
        with caplog.at_level(logging.WARNING, logger="app.utils.espn_helpers"):
            done_oriented = espn_helpers.orient_espn_event_to_row(done_event, done_ee)

        assert [
            r for r in caplog.records if "ESPN orientation SWAPPED" in r.message
        ] == []
        assert done_oriented.home_team.display_name == "Oklahoma Sooners"
        assert done_oriented.home_score == 70 and done_oriented.away_score == 105

    @pytest.mark.asyncio
    async def test_live_sync_orients_espn_teams_before_upsert_and_identity_registration(
        self, monkeypatch
    ):
        from app.tasks import espn_sync

        espn_helpers._LOGGED_SWAPPED_ORIENTATION_EVENTS.clear()
        event, ee = _swapped_wncaab_pair(status="completed", event_id=15358728)
        home_row = SimpleNamespace(id=10, name="Oklahoma Sooners", sport_id=7)
        away_row = SimpleNamespace(id=20, name="Michigan Wolverines", sport_id=7)

        class _Scalars:
            def __init__(self, items):
                self._items = items

            def all(self):
                return self._items

        class _Res:
            def __init__(self, items):
                self._items = items

            def scalars(self):
                return _Scalars(self._items)

        class _FakeSession:
            def __init__(self):
                self._calls = 0

            async def execute(self, _stmt):
                self._calls += 1
                if self._calls == 1:
                    return _Res([event])
                return _Res([home_row, away_row])

        upsert_calls = []
        registered_calls = []

        async def _fake_upsert(
            _session, team_name, espn_team, _sport_id, _cache, _stats
        ):
            upsert_calls.append((team_name, espn_team.display_name, espn_team.espn_id))
            return home_row if team_name == "Oklahoma Sooners" else away_row

        async def _fake_register(_session, h_team, a_team, reg_ee, _sport_key, _cache):
            registered_calls.append(
                (
                    h_team.name,
                    reg_ee.home_team.display_name,
                    reg_ee.home_team.espn_id,
                    a_team.name,
                    reg_ee.away_team.display_name,
                    reg_ee.away_team.espn_id,
                )
            )

        async def _noop(*_args, **_kwargs):
            return False

        async def _noop_fields(*_args, **_kwargs):
            return False

        monkeypatch.setattr(espn_sync, "apply_espn_respelling", lambda *_a, **_kw: None)

        await espn_sync._process_live_sport(
            session=_FakeSession(),
            sport_key="basketball_wncaab",
            espn_events=[ee],
            stats={"events_synced": 0},
            recently_completed_cutoff=datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc),
            started_cutoff=datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc),
            espn_names_match=lambda a, b: a == b,
            upsert_team_fn=_fake_upsert,
            register_identities_fn=_fake_register,
            match_event_fn=lambda *_a, **_kw: (ee, "espn_id"),
            update_fields_fn=_noop_fields,
            write_win_prob_fn=_noop,
            compute_stat_model_fn=_noop,
            create_unmatched_fn=_noop,
        )

        assert upsert_calls == [
            ("Oklahoma Sooners", "Oklahoma Sooners", "201"),
            ("Michigan Wolverines", "Michigan Wolverines", "130"),
        ]
        assert registered_calls == [
            (
                "Oklahoma Sooners",
                "Oklahoma Sooners",
                "201",
                "Michigan Wolverines",
                "Michigan Wolverines",
                "130",
            )
        ]

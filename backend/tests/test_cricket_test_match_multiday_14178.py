"""#14178: A cricket Test match is one row across all days, and does not mint per day."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.models.models import Base, Event, OddsSnapshot, Sport
from app.routes.events import get_event_odds_history_cached, list_events, resolve_served_event
from app.services.event_registry import (
    ODDS_LISTING_IS_NOT_A_DEREFERENCE,
    EventClaim,
    EventIdentity,
    _sport_id_cache,
    find_or_create_event,
)
from app.utils.event_twin_fold import fold_twin_events
from app.utils.serve_fold_absorbed import serve_fold_absorbed_rows


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc)


def _row(
    eid: int,
    ext: str | None,
    commence_iso: str,
    *,
    home: str = "New Zealand",
    away: str = "India",
    sport_key: str = "cricket_test_match",
    sport_id: int = 77,
    status: str = "suspended",
    sources: dict | None = None,
    home_score: int | None = None,
    away_score: int | None = None,
    espn_id: str | None = None,
    statpal_fixture_id: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=eid,
        sport_id=sport_id,
        sport=SimpleNamespace(key=sport_key),
        external_id=ext,
        espn_id=espn_id,
        statpal_fixture_id=statpal_fixture_id,
        home_team_name=home,
        away_team_name=away,
        commence_time=_utc(commence_iso),
        commence_time_source="odds_api",
        status=status,
        home_score=home_score,
        away_score=away_score,
        win_probability_sources=sources
        if sources is not None
        else {"betting_book_count": {"value": 1.0 if ext else 0.0}},
        event_tags=[],
        opening_home_probability=None,
        opening_away_probability=None,
    )


class _RegistryMemorySession:
    """Async session double supporting Step 1, Step 2, Step 2b, and Step 4 writes."""

    def __init__(self, sport_id: int = 77):
        self.sport_id = sport_id
        self.events: list[Event] = []
        self.anchors: dict[tuple[str, str, str], int] = {}
        self.next_id = 15356600
        self.anchor_writes: list[tuple[int, str, str]] = []

    def add(self, obj):
        if isinstance(obj, Event):
            if getattr(obj, "id", None) is None:
                obj.id = self.next_id
                self.next_id += 1
            self.events.append(obj)

    async def flush(self):
        return None

    async def rollback(self):
        return None

    async def execute(self, statement, params=None):
        sql = str(statement)
        if "event_provider_anchors" in sql:
            if "INSERT" in sql.upper() and params:
                key = (params["source"], params["source_id"], params["id_kind"])
                eid = int(params["event_id"])
                existing = self.anchors.get(key)
                if existing is None:
                    self.anchors[key] = eid
                    self.anchor_writes.append((eid, params["source"], params["source_id"]))
                    return _Res(first_row=(eid,))
                return _Res(first_row=None)
            if "SELECT event_id FROM event_provider_anchors" in sql and params:
                key = (params["source"], params["source_id"], params["id_kind"])
                eid = self.anchors.get(key)
                return _Res(first_row=(eid,) if eid is not None else None)
            return _Res()

        compiled = statement.compile().params
        if "FROM sports" in sql:
            return _Res(first_row=SimpleNamespace(id=self.sport_id))

        if "WHERE events.external_id =" in sql:
            ext = next(iter(compiled.values()))
            found = next((e for e in self.events if e.external_id == ext), None)
            return _Res(scalar=found)

        if "WHERE events.id =" in sql:
            eid = next(iter(compiled.values()))
            found = next((e for e in self.events if e.id == eid), None)
            return _Res(scalar=found)

        if "SELECT events.external_id" in sql and params:
            eid = params["event_id"]
            ev = next((e for e in self.events if e.id == eid), None)
            if ev is None:
                return _Res(first_row=None)
            return _Res(first_row=(ev.espn_id, ev.external_id, ev.statpal_fixture_id))

        if "FROM events" in sql:
            # Candidate scan in _find_multiday_cricket_test_anchor_event
            ordered = sorted(self.events, key=lambda e: (e.commence_time, e.id))
            return _Res(rows=ordered)

        return _Res()


class _Res:
    def __init__(self, *, scalar=None, rows=None, first_row=None):
        self._scalar = scalar
        self._rows = rows or []
        self._first = first_row

    def scalar_one_or_none(self):
        return self._scalar

    def scalars(self):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._first


@pytest.fixture(autouse=True)
def _seed_registry_sport():
    _sport_id_cache["cricket_test_match"] = 77
    _sport_id_cache["baseball_mlb"] = 78
    yield
    _sport_id_cache.pop("cricket_test_match", None)
    _sport_id_cache.pop("baseball_mlb", None)


class TestProductionFiveDaySpecimenFold:
    def test_nz_v_india_five_days_collapse_to_day_one_preserving_sources(self):
        days = [
            _row(
                15353332,
                "b7adb0aa06320363df4bfe6b6c90bc72",
                "2026-11-26T22:00:00Z",
                sources={"betting_book_count": {"value": 1.0}},
            ),
            _row(
                15354904,
                "535c4ca1f9ce8c46343531eae8a8ae51",
                "2026-11-27T22:00:00Z",
                sources={"betting": {"value": 0.25}, "betting_book_count": {"value": 1.0}},
            ),
            _row(15355284, "9f971f6e19cd233346fbf1cc6fd1645c", "2026-11-28T22:00:00Z"),
            _row(15355818, "fe4244f352619fcd98ca1a551edfec0c", "2026-11-29T22:00:00Z"),
            _row(15356462, "4e2c3aa84121e295b53d09746b8bd770", "2026-11-30T22:00:00Z"),
        ]
        res = fold_twin_events(days)
        assert [e.id for e in res.events] == [15353332]
        assert res.dropped_ids == [15354904, 15355284, 15355818, 15356462]
        assert res.survivor_of == {
            15354904: 15353332,
            15355284: 15353332,
            15355818: 15353332,
            15356462: 15353332,
        }
        assert res.merged_sources[15353332]["betting"]["value"] == 0.25

    def test_consecutive_tests_in_two_test_series_stay_separate(self):
        # Test 1 (Nov 18..22) and Test 2 (Nov 26..30) are separate Tests
        test1 = [
            _row(15349834, "6a5d182a990740229671bb8d173d35d5", "2026-11-18T22:00:00Z"),
            _row(15351318, "d68619f9f0d18808c5629bc369dbe651", "2026-11-19T22:00:00Z"),
            _row(15351713, "f83dc8a70d26c2573a3a7c029a877c9f", "2026-11-20T22:00:00Z"),
            _row(15352108, "fa9f042a0266c7e2b087400ae5a5d7a3", "2026-11-21T22:00:00Z"),
            _row(15352710, "e4bf6bb6d218aa5f21d99414b652b17e", "2026-11-22T22:00:00Z"),
        ]
        test2 = [
            _row(15353332, "b7adb0aa06320363df4bfe6b6c90bc72", "2026-11-26T22:00:00Z"),
            _row(15354904, "535c4ca1f9ce8c46343531eae8a8ae51", "2026-11-27T22:00:00Z"),
            _row(15355284, "9f971f6e19cd233346fbf1cc6fd1645c", "2026-11-28T22:00:00Z"),
            _row(15355818, "fe4244f352619fcd98ca1a551edfec0c", "2026-11-29T22:00:00Z"),
            _row(15356462, "4e2c3aa84121e295b53d09746b8bd770", "2026-11-30T22:00:00Z"),
        ]
        res = fold_twin_events(test1 + test2)
        assert [e.id for e in res.events] == [15349834, 15353332]

    def test_mid_series_list_from_test1_day5_onward_keeps_two_tests_separate(self):
        # Test 1 day 5 (Nov 22) + Test 2 days 1..5 (Nov 26..30) must stay two Tests.
        test1_day5 = _row(
            15352710, "e4bf6bb6d218aa5f21d99414b652b17e", "2026-11-22T22:00:00Z"
        )
        test2 = [
            _row(15353332, "b7adb0aa06320363df4bfe6b6c90bc72", "2026-11-26T22:00:00Z"),
            _row(15354904, "535c4ca1f9ce8c46343531eae8a8ae51", "2026-11-27T22:00:00Z"),
            _row(15355284, "9f971f6e19cd233346fbf1cc6fd1645c", "2026-11-28T22:00:00Z"),
            _row(15355818, "fe4244f352619fcd98ca1a551edfec0c", "2026-11-29T22:00:00Z"),
            _row(15356462, "4e2c3aa84121e295b53d09746b8bd770", "2026-11-30T22:00:00Z"),
        ]
        res = fold_twin_events([test1_day5] + test2)
        assert [e.id for e in res.events] == [15352710, 15353332]

    def test_test1_day5_and_test2_day1_pair_stays_separate(self):
        # Four days apart (Nov 22 and Nov 26): consecutive chaining rejects bridging.
        test1_day5 = _row(
            15352710, "e4bf6bb6d218aa5f21d99414b652b17e", "2026-11-22T22:00:00Z"
        )
        test2_day1 = _row(
            15353332, "b7adb0aa06320363df4bfe6b6c90bc72", "2026-11-26T22:00:00Z"
        )
        res = fold_twin_events([test1_day5, test2_day1])
        assert [e.id for e in res.events] == [15352710, 15353332]

    def test_minor_over_rate_start_shift_folds_but_wide_hour_gap_refuses(self):
        day1 = _row(1, "ext1", "2026-09-09T10:00:00Z", home="England", away="Pakistan")
        day2 = _row(2, "ext2", "2026-09-10T10:00:00Z", home="England", away="Pakistan")
        day3_early = _row(3, "ext3", "2026-09-11T09:30:00Z", home="England", away="Pakistan")
        day3_different_hour = _row(4, "ext4", "2026-09-11T15:30:00Z", home="England", away="Pakistan")
        res = fold_twin_events([day1, day2, day3_early, day3_different_hour])
        assert [e.id for e in res.events] == [1, 4]


class TestIngestionGuardDoesNotMintPerDay:
    @pytest.mark.asyncio
    async def test_days_two_to_five_anchor_to_day_one_without_minting_rows(self):
        session = _RegistryMemorySession()
        day1_id = "193dce1a41e8f2da487d842a132eca0e"
        day1, created1 = await find_or_create_event(
            session,
            EventIdentity(
                sport_key="cricket_test_match",
                home_team_name="Australia",
                away_team_name="New Zealand",
                commence_time=_utc("2026-12-09T02:20:00Z"),
                claim=EventClaim(
                    "odds_api", day1_id, schedule_derived=ODDS_LISTING_IS_NOT_A_DEREFERENCE
                ),
                commence_time_source="odds_api",
                status="scheduled",
            ),
        )
        assert created1 is True
        assert day1.external_id == day1_id

        # Stumps pass marks Day 1 suspended
        day1.status = "suspended"

        # Days 2..5 arrive with new Odds API ids (+1d..+4d at same play hour)
        day_ids = [
            ("22222222222222222222222222222222", "2026-12-10T02:20:00Z"),
            ("33333333333333333333333333333333", "2026-12-11T02:10:00Z"),
            ("44444444444444444444444444444444", "2026-12-12T02:20:00Z"),
            ("55555555555555555555555555555555", "2026-12-13T02:20:00Z"),
        ]
        for did, iso in day_ids:
            ev, created = await find_or_create_event(
                session,
                EventIdentity(
                    sport_key="cricket_test_match",
                    home_team_name="Australia",
                    away_team_name="New Zealand",
                    commence_time=_utc(iso),
                    claim=EventClaim(
                        "odds_api", did, schedule_derived=ODDS_LISTING_IS_NOT_A_DEREFERENCE
                    ),
                    commence_time_source="odds_api",
                    status="scheduled",
                ),
            )
            assert created is False
            assert ev.id == day1.id
            assert ev.external_id == day1_id
            assert ev.commence_time == _utc("2026-12-09T02:20:00Z")

            # Subsequent poll of that day id hits Step 2 via event_provider_anchors (#8278)
            ev2, created2 = await find_or_create_event(
                session,
                EventIdentity(
                    sport_key="cricket_test_match",
                    home_team_name="Australia",
                    away_team_name="New Zealand",
                    commence_time=_utc(iso),
                    claim=EventClaim(
                        "odds_api", did, schedule_derived=ODDS_LISTING_IS_NOT_A_DEREFERENCE
                    ),
                    commence_time_source="odds_api",
                    status="live",
                ),
            )
            assert created2 is False
            assert ev2.id == day1.id

        assert len(session.events) == 1

        # Second Test in the series (8 days after Test 1 Day 1) MUST mint its own row
        test2, created_t2 = await find_or_create_event(
            session,
            EventIdentity(
                sport_key="cricket_test_match",
                home_team_name="Australia",
                away_team_name="New Zealand",
                commence_time=_utc("2026-12-17T02:20:00Z"),
                claim=EventClaim(
                    "odds_api",
                    "66666666666666666666666666666666",
                    schedule_derived=ODDS_LISTING_IS_NOT_A_DEREFERENCE,
                ),
                commence_time_source="odds_api",
                status="scheduled",
            ),
        )
        assert created_t2 is True
        assert test2.id != day1.id
        assert len(session.events) == 2

    @pytest.mark.asyncio
    async def test_ruling_048_refuses_idless_claim_or_non_test_sport(self):
        session = _RegistryMemorySession()
        day1, _ = await find_or_create_event(
            session,
            EventIdentity(
                sport_key="cricket_test_match",
                home_team_name="Australia",
                away_team_name="New Zealand",
                commence_time=_utc("2026-12-09T02:20:00Z"),
                claim=EventClaim(
                    "odds_api",
                    "193dce1a41e8f2da487d842a132eca0e",
                    schedule_derived=ODDS_LISTING_IS_NOT_A_DEREFERENCE,
                ),
                commence_time_source="odds_api",
                status="scheduled",
            ),
        )
        # Id-less Kalshi claim cannot absorb even on consecutive day clock
        kalshi_ev, kalshi_created = await find_or_create_event(
            session,
            EventIdentity(
                sport_key="cricket_test_match",
                home_team_name="Australia",
                away_team_name="New Zealand",
                commence_time=_utc("2026-12-10T02:20:00Z"),
                claim=EventClaim("kalshi", "KXCRICKET-TEST-DEC10", schedule_derived=False),
                commence_time_source="kalshi",
                status="scheduled",
            ),
        )
        assert kalshi_created is True
        assert kalshi_ev.id != day1.id

        # Non-Test sport (e.g. MLB series games +24h apart) NEVER merges here
        mlb1, c1 = await find_or_create_event(
            session,
            EventIdentity(
                sport_key="baseball_mlb",
                home_team_name="Boston Red Sox",
                away_team_name="New York Yankees",
                commence_time=_utc("2026-12-09T23:10:00Z"),
                claim=EventClaim(
                    "odds_api", "aaaa1111aaaa1111aaaa1111aaaa1111",
                    schedule_derived=ODDS_LISTING_IS_NOT_A_DEREFERENCE,
                ),
                commence_time_source="odds_api",
                status="scheduled",
            ),
        )
        mlb2, c2 = await find_or_create_event(
            session,
            EventIdentity(
                sport_key="baseball_mlb",
                home_team_name="Boston Red Sox",
                away_team_name="New York Yankees",
                commence_time=_utc("2026-12-10T23:10:00Z"),
                claim=EventClaim(
                    "odds_api", "bbbb2222bbbb2222bbbb2222bbbb2222",
                    schedule_derived=ODDS_LISTING_IS_NOT_A_DEREFERENCE,
                ),
                commence_time_source="odds_api",
                status="scheduled",
            ),
        )
        assert c1 is True and c2 is True and mlb1.id != mlb2.id


class _SyncAsAsync:
    def __init__(self, session: Session):
        self._session = session

    async def execute(self, statement, *args):
        frozen = self._session.execute(statement, *args).freeze()
        for obj in list(self._session.identity_map.values()):
            for col in ("commence_time", "completed_at", "captured_at"):
                value = getattr(obj, col, None)
                if isinstance(value, datetime) and value.tzinfo is None:
                    set_committed_value(obj, col, value.replace(tzinfo=timezone.utc))
        return frozen()


class TestEndToEndSqliteListAndEventPage:
    @pytest.mark.asyncio
    async def test_list_events_and_event_history_show_one_match_carrying_all_days(self):
        eng = create_engine("sqlite://")
        Base.metadata.create_all(eng)
        base_day = datetime.now(timezone.utc).replace(
            hour=22, minute=0, second=0, microsecond=0
        ) - timedelta(days=5)
        ids = [
            ("b7adb0aa06320363df4bfe6b6c90bc72", 0),
            ("535c4ca1f9ce8c46343531eae8a8ae51", 1),
            ("9f971f6e19cd233346fbf1cc6fd1645c", 2),
            ("fe4244f352619fcd98ca1a551edfec0c", 3),
            ("4e2c3aa84121e295b53d09746b8bd770", 4),
        ]
        created_ids: list[int] = []
        with Session(eng) as s:
            s.add(Sport(id=77, key="cricket_test_match", name="Test Matches", active=True))
            s.flush()
            for idx, (ext, day_offset) in enumerate(ids):
                ev = Event(
                    sport_id=77,
                    external_id=ext,
                    home_team_name="New Zealand",
                    away_team_name="India",
                    commence_time=base_day + timedelta(days=day_offset),
                    commence_time_source="odds_api",
                    status="suspended",
                    win_probability_sources={
                        "betting_book_count": {"value": 1.0 if idx == 0 else 0.0}
                    },
                )
                s.add(ev)
                s.flush()
                created_ids.append(ev.id)
                s.add(
                    OddsSnapshot(
                        event_id=ev.id,
                        bookmaker="betrivers",
                        home_win_probability=0.37 - idx * 0.05,
                        away_win_probability=0.44 + idx * 0.05,
                        captured_at=base_day + timedelta(days=day_offset, hours=8),
                    )
                )
            s.commit()

        day1_id, day5_id = created_ids[0], created_ids[4]
        with Session(eng) as s:
            db = _SyncAsAsync(s)
            day1_ev = s.get(Event, day1_id)
            day5_ev = s.get(Event, day5_id)

            # 1) list_events shows ONE row (Day 1)
            listed = await list_events(
                sport="cricket_test_match",
                status=None,
                days=7,
                past_days=14,
                limit=200,
                offset=0,
                db=db,
            )
            assert [e["id"] for e in listed["events"]] == [day1_id]

            # 2) serve_fold_absorbed_rows on Day 1 absorbs Days 2..5
            absorbed = await serve_fold_absorbed_rows(db, day1_ev)
            assert [r.id for r in absorbed] == created_ids[1:]

            # 3) opening Day 5 resolves directly to Day 1
            served = await resolve_served_event(db, day5_ev, requested_id=day5_id)
            assert served.event_id == day1_id

            # 4) /history on Day 1 (and Day 5) carries ALL 5 days' snapshots
            raw1 = await get_event_odds_history_cached(
                day1_id, hours=240, chart_range="all", db=db, fresh=True
            )
            raw5 = await get_event_odds_history_cached(
                day5_id, hours=240, chart_range="all", db=db, fresh=True
            )
            hist1 = json.loads(raw1.body) if hasattr(raw1, "body") else raw1
            hist5 = json.loads(raw5.body) if hasattr(raw5, "body") else raw5
            assert len(hist1["history"]) == 5
            assert hist5["event_id"] == day1_id
            assert len(hist5["history"]) == 5

        eng.dispose()

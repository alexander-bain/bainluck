"""#14796 step 1: separate unchanged-blend hash mismatches from real blend divergence."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging

import pytest
from sqlalchemy import BigInteger, create_engine, event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import Base, Event, ProbabilityPublication, Sport
from app.utils import probability_publication as pp

_LOGGER = "app.utils.probability_publication"


@compiles(BigInteger, "sqlite")
def _bigint_on_sqlite(type_, compiler, **kw):
    return "INTEGER"


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):
    return "TEXT"


def _obs(
    source: str,
    value: float | None,
    bag: dict,
    *,
    rev: int = 1,
    evidence: dict | None = None,
    publication_writer: str | None = None,
) -> dict:
    return {
        "source": source,
        "value": value,
        "removed": value is None,
        "rev": rev,
        "stamped_at": datetime.now(timezone.utc).isoformat(),
        "returned_sources": dict(bag),
        "metadata_keys": [],
        "prior_txn_row_write": False,
        "evidence": evidence,
        "publication_writer": publication_writer,
    }


def _sqlite_session_factory():
    wanted = [
        t
        for t in Base.metadata.sorted_tables
        if t.name in {"sports", "events", "probability_publications"}
    ]
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _register_sqlite_clock_timestamp(dbapi_conn, _conn_record):
        dbapi_conn.create_function(
            "clock_timestamp", 0, lambda: datetime.now(timezone.utc).isoformat()
        )

    Base.metadata.create_all(engine, tables=wanted)
    return engine


def _install_sqlite_conflict_handler(monkeypatch):
    """Emulate `ON CONFLICT DO NOTHING RETURNING` cleanly on SQLite."""
    from sqlalchemy import insert

    class _CompatInsert:
        def __init__(self, table):
            self._stmt = insert(table)

        def values(self, rows):
            self._stmt = self._stmt.values(rows)
            return self

        def on_conflict_do_nothing(self, index_elements=None):
            del index_elements
            self._stmt = self._stmt.prefix_with("OR IGNORE")
            return self

        def returning(self, *cols):
            self._stmt = self._stmt.returning(*cols)
            return self._stmt

    monkeypatch.setattr(pp, "pg_insert", lambda table: _CompatInsert(table))


def _seed_event_and_kept_pub(
    engine,
    *,
    event_id: int,
    sources: dict,
    rev: int,
    status: str,
    espn_win_prob_home: float | None,
    opening_home_probability: float | None,
    evidence: dict | None = None,
    recorded_at: datetime | None = None,
) -> dict:
    sport = Sport(id=1, key="basketball_nba", name="NBA", group="Basketball", active=True)
    event = Event(
        id=event_id,
        sport_id=1,
        external_id=f"ext_{event_id}",
        home_team_name="Home",
        away_team_name="Away",
        commence_time=datetime.now(timezone.utc),
        status=status,
        espn_win_prob_home=espn_win_prob_home,
        opening_home_probability=opening_home_probability,
        win_probability_sources=dict(sources),
        win_probability_sources_rev=rev,
        box_score_data={},
    )
    pub = pp.build_publication(
        event_id=event_id,
        sources=sources,
        rev=rev,
        status=status,
        espn_win_prob_home=espn_win_prob_home,
        opening_home_probability=opening_home_probability,
        observations=[_obs("betting", None, sources, rev=rev, evidence=evidence)],
        queued_frame=None,
    )
    recorded_at = recorded_at or datetime.now(timezone.utc)
    with Session(engine) as s:
        if s.get(Sport, 1) is None:
            s.add(sport)
        s.add(event)
        s.add(
            ProbabilityPublication(
                **pub,
                txn_started_at=recorded_at - timedelta(seconds=1),
                recorded_at=recorded_at,
            )
        )
        s.commit()
    return pub


def test_blends_equal_and_diff_hashed_fields():
    assert pp._blends_equal(None, None) is True
    assert pp._blends_equal(0.5, 0.5000001) is True
    assert pp._blends_equal(0.5, 0.500001) is False
    assert pp._blends_equal(0.5, None) is False

    kept = pp.build_publication(
        event_id=10,
        sources={"polymarket": 0.84},
        rev=1,
        status="scheduled",
        espn_win_prob_home=None,
        opening_home_probability=0.80,
        observations=[_obs("betting", None, {"polymarket": 0.84}, rev=1)],
        queued_frame=None,
    )
    refused = pp.build_publication(
        event_id=10,
        sources={"polymarket": 0.84},
        rev=1,
        status="scheduled",
        espn_win_prob_home=None,
        opening_home_probability=0.82,
        observations=[_obs("betting", None, {"polymarket": 0.84}, rev=1)],
        queued_frame=None,
    )
    assert kept["blend_probability"] == refused["blend_probability"] == 0.84
    assert kept["payload_sha256"] != refused["payload_sha256"]
    assert pp._diff_hashed_fields(kept, refused) == ["opening_home_probability"]


def test_same_blend_mismatch_is_counted_and_summarized_at_info_never_error(
    monkeypatch, caplog
):
    pp._reset_divergent_log_state_for_tests()
    _install_sqlite_conflict_handler(monkeypatch)
    now_s = [100.0]
    monkeypatch.setattr(pp, "_mono", lambda: now_s[0])

    caplog.set_level(logging.INFO, logger=_LOGGER)
    engine = _sqlite_session_factory()
    try:
        bag = {"polymarket": 0.84}
        _seed_event_and_kept_pub(
            engine,
            event_id=15358590,
            sources=bag,
            rev=1,
            status="scheduled",
            espn_win_prob_home=None,
            opening_home_probability=0.80,
        )
        # Non-bag `opening_home_probability` moves; `rev` stays 1 and blend stays 0.84.
        with Session(engine) as s:
            ev = s.get(Event, 15358590)
            ev.opening_home_probability = 0.82
            s.commit()

        obs = _obs("betting", None, bag, rev=1)
        caplog.clear()
        with Session(engine) as s:
            counts1 = pp.record_committing_publications(s, [(15358590, obs, None)])
        assert counts1["divergent"] == 1
        assert counts1["divergent_same_blend"] == 1
        assert counts1["divergent_blend_changed"] == 0
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert not caplog.records  # window not elapsed yet

        # Second mismatch before 60s stays quiet too.
        now_s[0] = 120.0
        with Session(engine) as s:
            counts2 = pp.record_committing_publications(s, [(15358590, obs, None)])
        assert counts2["divergent_same_blend"] == 1
        assert not caplog.records

        # Once 60s elapse, one INFO summary emits with count and differing field.
        now_s[0] = 161.0
        with Session(engine) as s:
            counts3 = pp.record_committing_publications(s, [(15358590, obs, None)])
        assert counts3["divergent_same_blend"] == 1
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
        info_records = [r for r in caplog.records if r.name == _LOGGER]
        assert len(info_records) == 1
        msg = info_records[0].getMessage()
        assert info_records[0].levelno == logging.INFO
        assert "count=3" in msg
        assert "events=1" in msg
        assert "opening_home_probability=3" in msg
    finally:
        engine.dispose()
        pp._reset_divergent_log_state_for_tests()


@pytest.mark.parametrize(
    "evidence,kept_writer", [(None, "unknown"), ({"rule": "median"}, "odds_poll")]
)
def test_blend_change_logs_error_once_per_event_rev_refused_hash_with_both_blends(
    monkeypatch, caplog, evidence, kept_writer
):
    pp._reset_divergent_log_state_for_tests()
    _install_sqlite_conflict_handler(monkeypatch)
    caplog.set_level(logging.INFO, logger=_LOGGER)
    engine = _sqlite_session_factory()
    try:
        bag = {"kalshi": 0.8, "betting": 0.4}
        kept_recorded_at = datetime(2000, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        kept_pub = _seed_event_and_kept_pub(
            engine,
            event_id=99001,
            sources=bag,
            rev=2,
            status="live",
            espn_win_prob_home=None,
            opening_home_probability=None,
            evidence=evidence,
            recorded_at=kept_recorded_at,
        )
        # Status flips live -> completed without rev moving; kalshi drops out so blend shifts 0.6 -> 0.4.
        with Session(engine) as s:
            ev = s.get(Event, 99001)
            ev.status = "completed"
            s.commit()

        obs = _obs(
            "stat_model", None, bag, rev=2, publication_writer="espn_game_sync"
        )
        caplog.clear()
        with Session(engine) as s:
            counts1 = pp.record_committing_publications(s, [(99001, obs, None)])
        assert counts1["divergent"] == 1
        assert counts1["divergent_blend_changed"] == 1
        assert counts1["divergent_same_blend"] == 0

        err_records = [
            r for r in caplog.records if r.name == _LOGGER and r.levelno == logging.ERROR
        ]
        assert len(err_records) == 1
        msg = err_records[0].getMessage()
        assert "DIVERGENT" in msg
        assert "kept_blend=0.6" in msg
        assert "refused_blend=0.4" in msg
        assert "kept_status=live" in msg
        assert "refused_status=completed" in msg
        assert f"kept_writer={kept_writer} " in msg
        assert "refused_writer=espn_game_sync " in msg
        assert "kept_tier=sources refused_tier=sources" in msg
        assert "kept_recorded_at=2000-01-02T03:04:05 " in msg
        assert "blend" in msg
        assert "status" in msg
        assert kept_pub["payload_sha256"] in msg

        # Identical poll repeat on same (event, rev, refused_sha) emits 0 additional ERROR lines.
        caplog.clear()
        with Session(engine) as s:
            counts2 = pp.record_committing_publications(s, [(99001, obs, None)])
        assert counts2["divergent_blend_changed"] == 1
        assert not [
            r for r in caplog.records if r.name == _LOGGER and r.levelno == logging.ERROR
        ]

        # A distinct refused hash on the same (event, rev) logs a new ERROR line.
        with Session(engine) as s:
            ev = s.get(Event, 99001)
            ev.espn_win_prob_home = 0.25
            s.commit()
        with Session(engine) as s:
            pp.record_committing_publications(s, [(99001, obs, None)])
        err_records2 = [
            r for r in caplog.records if r.name == _LOGGER and r.levelno == logging.ERROR
        ]
        assert len(err_records2) == 1
        assert "espn_win_prob_home" in err_records2[0].getMessage()
    finally:
        engine.dispose()
        pp._reset_divergent_log_state_for_tests()


def test_idempotent_repeat_reads_only_payload_sha256(monkeypatch):
    pp._reset_divergent_log_state_for_tests()
    _install_sqlite_conflict_handler(monkeypatch)
    engine = _sqlite_session_factory()
    executed: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record_sql(_conn, _cursor, statement, _params, _ctx, _executemany):
        if "SELECT " in statement and "probability_publications" in statement:
            executed.append(statement)

    try:
        bag = {"polymarket": 0.84}
        _seed_event_and_kept_pub(
            engine,
            event_id=99101,
            sources=bag,
            rev=1,
            status="scheduled",
            espn_win_prob_home=None,
            opening_home_probability=0.80,
        )
        executed.clear()
        obs = _obs("betting", None, bag, rev=1)
        with Session(engine) as s:
            counts = pp.record_committing_publications(s, [(99101, obs, None)])
        assert counts["idempotent"] == 1
        assert counts["divergent"] == 0
        assert len(executed) == 1
        assert "payload_sha256" in executed[0]
        for heavy_col in ("blend_probability", "sources", "blend_inputs", "event_status"):
            assert heavy_col not in executed[0]
    finally:
        engine.dispose()
        pp._reset_divergent_log_state_for_tests()


def test_diagnosis_fault_does_not_roll_back_inserted_rows(monkeypatch, caplog):
    pp._reset_divergent_log_state_for_tests()
    _install_sqlite_conflict_handler(monkeypatch)
    caplog.set_level(logging.WARNING, logger=_LOGGER)
    engine = _sqlite_session_factory()
    try:
        bag = {"polymarket": 0.84}
        _seed_event_and_kept_pub(
            engine,
            event_id=99102,
            sources=bag,
            rev=2,
            status="live",
            espn_win_prob_home=None,
            opening_home_probability=0.80,
        )
        with Session(engine) as s:
            ev = s.get(Event, 99102)
            ev.opening_home_probability = 0.82
            s.add(
                Event(
                    id=99103,
                    sport_id=1,
                    external_id="ext_99103",
                    home_team_name="Home2",
                    away_team_name="Away2",
                    commence_time=datetime.now(timezone.utc),
                    status="live",
                    win_probability_sources={"mlb": 0.6},
                    win_probability_sources_rev=1,
                    box_score_data={},
                )
            )
            s.commit()

        monkeypatch.setattr(
            pp,
            "_diff_hashed_fields",
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("unexpected shape")),
        )

        entries = [
            (99102, _obs("betting", None, bag, rev=2), None),
            (99103, _obs("mlb", 0.6, {"mlb": 0.6}, rev=1), None),
        ]
        with Session(engine) as s:
            counts = pp.record_committing_publications(s, entries)
            s.commit()

        assert counts["inserted"] == 1
        assert counts["divergent"] == 1
        assert counts["diagnosis_errors"] == 1
        assert counts.get("failed", 0) == 0

        with Session(engine) as s:
            row = (
                s.query(ProbabilityPublication)
                .filter(ProbabilityPublication.event_id == 99103)
                .one_or_none()
            )
            assert row is not None
            assert row.rev == 1
            assert row.blend_probability == pytest.approx(0.6)
        assert "divergence diagnosis failed" in caplog.text
    finally:
        engine.dispose()
        pp._reset_divergent_log_state_for_tests()


def test_conflict_missing_existing_row_is_counted_under_its_own_key(
    monkeypatch, caplog
):
    pp._reset_divergent_log_state_for_tests()
    _install_sqlite_conflict_handler(monkeypatch)
    caplog.set_level(logging.WARNING, logger=_LOGGER)
    engine = _sqlite_session_factory()
    try:
        bag = {"polymarket": 0.84}
        _seed_event_and_kept_pub(
            engine,
            event_id=99104,
            sources=bag,
            rev=1,
            status="scheduled",
            espn_win_prob_home=None,
            opening_home_probability=0.80,
        )

        @event.listens_for(engine, "before_cursor_execute")
        def _delete_before_hash_lookup(
            _conn, cursor, statement, _params, _ctx, _executemany
        ):
            if (
                "SELECT " in statement
                and "payload_sha256" in statement
                and "probability_publications" in statement
            ):
                aux = cursor.connection.cursor()
                aux.execute("DELETE FROM probability_publications WHERE event_id = 99104")
                aux.close()

        obs = _obs("betting", None, bag, rev=1)
        with Session(engine) as s:
            counts = pp.record_committing_publications(s, [(99104, obs, None)])
        assert counts["inserted"] == 0
        assert counts["conflict_missing"] == 1
        assert counts["divergent"] == 0
        assert "no existing row" in caplog.text
    finally:
        engine.dispose()
        pp._reset_divergent_log_state_for_tests()


def test_withdrawal_from_opening_tier_bumps_rev_without_error_and_repeats_idempotently(
    monkeypatch, caplog
):
    pp._reset_divergent_log_state_for_tests()
    _install_sqlite_conflict_handler(monkeypatch)
    caplog.set_level(logging.INFO, logger=_LOGGER)
    engine = _sqlite_session_factory()
    try:
        # Simulate a legacy pre-#12855 opening-tier row stored at rev=0 while the
        # current codebase computes (None, None) for the same empty source bag.
        with Session(engine) as s:
            s.add(Sport(id=1, key="basketball_nba", name="NBA", group="Basketball", active=True))
            s.add(
                Event(
                    id=99105,
                    sport_id=1,
                    external_id="ext_99105",
                    home_team_name="Home",
                    away_team_name="Away",
                    commence_time=datetime.now(timezone.utc),
                    status="scheduled",
                    opening_home_probability=0.58,
                    win_probability_sources={},
                    win_probability_sources_rev=0,
                    box_score_data={},
                )
            )
            s.add(
                ProbabilityPublication(
                    event_id=99105,
                    rev=0,
                    schema_version=pp.SCHEMA_VERSION,
                    sources={},
                    event_status="scheduled",
                    blend_inputs={"espn_win_prob_home": None, "opening_home_probability": 0.58},
                    blend_probability=0.58,
                    blend_tier="opening",
                    blend_method=pp.BLEND_METHOD,
                    source_clocks={},
                    removed_sources=[],
                    observations=[_obs("betting", None, {}, rev=0)],
                    coverage=pp.COVERAGE_COMPLETE,
                    uncovered_keys=[],
                    unobserved_bumps=0,
                    prior_txn_row_write=False,
                    queued_frame=None,
                    queued_frame_matches=None,
                    payload_sha256="legacy_opening_sha",
                    txn_started_at=datetime.now(timezone.utc),
                    recorded_at=datetime.now(timezone.utc),
                )
            )
            s.commit()

        obs0 = _obs("betting", None, {}, rev=0)
        caplog.clear()
        with Session(engine) as s:
            ev = s.get(Event, 99105)
            counts1 = pp.record_committing_publications(s, [(99105, obs0, None)])
            assert ev.win_probability_sources_rev == 1
            s.commit()

        assert counts1["withdrawn"] == 1
        assert counts1["inserted"] == 1
        assert counts1["divergent"] == 0
        assert counts1["divergent_blend_changed"] == 0
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
        info_msgs = [
            r.getMessage() for r in caplog.records if r.name == _LOGGER and r.levelno == logging.INFO
        ]
        assert len(info_msgs) == 1
        assert "recorded withdrawal at new rev" in info_msgs[0]
        assert "old_rev=0 new_rev=1" in info_msgs[0]

        with Session(engine) as s:
            rows = (
                s.query(ProbabilityPublication)
                .filter(ProbabilityPublication.event_id == 99105)
                .order_by(ProbabilityPublication.rev)
                .all()
            )
            assert [r.rev for r in rows] == [0, 1]
            assert float(rows[0].blend_probability) == pytest.approx(0.58)
            assert rows[1].blend_probability is None
            assert rows[1].blend_tier is None
            assert rows[1].coverage == pp.COVERAGE_COMPLETE

        # Second write at bumped rev=1 is idempotent: no new bump, no extra row, no ERROR.
        caplog.clear()
        obs1 = _obs("betting", None, {}, rev=1)
        with Session(engine) as s:
            counts2 = pp.record_committing_publications(s, [(99105, obs1, None)])
            s.commit()
        assert counts2["idempotent"] == 1
        assert counts2["withdrawn"] == 0
        assert counts2["divergent"] == 0
        assert not [r for r in caplog.records if r.name == _LOGGER]
    finally:
        engine.dispose()
        pp._reset_divergent_log_state_for_tests()

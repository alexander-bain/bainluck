"""#15604 — a tagged twin with a swapped final score never contributes ESPN lines or figures."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.routes.events import get_event_odds_history
from app.utils.proven_duplicates import (
    DUPLICATE_TAG_PREFIX,
    folded_probability_sources_batch,
    folded_probability_sources_with_revision,
    scores_are_swapped,
)


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows

    def scalars(self):
        return self

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None

    def first(self):
        return self._rows[0] if self._rows else None


class _FoldSession:
    def __init__(self, rows):
        self._rows = rows

    async def execute(self, stmt):
        return _Result(self._rows)


class _HistorySession:
    """Minimal AsyncSession stub serving Event, Sport, and series tables for ``get_event_odds_history``."""

    def __init__(self, *, event, twin, sport, wp_snapshots, score_snapshots):
        self.event = event
        self.twin = twin
        self.sport = sport
        self.wp_snapshots = wp_snapshots
        self.score_snapshots = score_snapshots

    async def execute(self, stmt):
        sql = str(stmt)
        if "FROM win_prob_snapshots" in sql:
            return _Result(self.wp_snapshots)
        if "FROM score_snapshots" in sql:
            return _Result(self.score_snapshots)
        if "FROM odds_snapshots" in sql or "FROM espn_snapshots" in sql:
            return _Result([])
        if "FROM sports" in sql:
            cols = [c.get("name") for c in stmt.column_descriptions]
            if cols == ["id", "key"]:
                return _Result([(self.sport.id, self.sport.key)])
            return _Result([self.sport])
        if "FROM events" in sql:
            cols = [c.get("name") for c in stmt.column_descriptions]
            if cols == ["Event"]:
                return _Result([self.event])
            if "home_score" in cols and "away_score" in cols and "win_probability_sources" in cols:
                return _Result(
                    [
                        (
                            self.event.id,
                            self.event.home_team_name,
                            self.event.away_team_name,
                            self.event.win_probability_sources,
                            1,
                            False,
                            self.event.home_team_id,
                            self.event.away_team_id,
                            self.event.home_score,
                            self.event.away_score,
                        ),
                        (
                            self.twin.id,
                            self.twin.home_team_name,
                            self.twin.away_team_name,
                            self.twin.win_probability_sources,
                            2,
                            True,
                            self.twin.home_team_id,
                            self.twin.away_team_id,
                            self.twin.home_score,
                            self.twin.away_score,
                        ),
                    ]
                )
            if cols == ["id", "home_score", "away_score"]:
                return _Result([(self.twin.id, self.twin.home_score, self.twin.away_score)])
            if "home_team_id" in cols and "away_team_id" in cols:
                return _Result(
                    [
                        (
                            self.event.id,
                            self.event.home_team_name,
                            self.event.away_team_name,
                            self.event.home_team_id,
                            self.event.away_team_id,
                        ),
                        (
                            self.twin.id,
                            self.twin.home_team_name,
                            self.twin.away_team_name,
                            self.twin.home_team_id,
                            self.twin.away_team_id,
                        ),
                    ]
                )
            return _Result([])
        return _Result([])


class TestScoresAreSwappedFold:
    def test_swapped_non_tied_scores_detected(self):
        assert scores_are_swapped(61, 69, 69, 61) is True
        assert scores_are_swapped(61, 69, 61, 69) is False
        assert scores_are_swapped(65, 65, 65, 65) is False
        assert scores_are_swapped(61, 69, None, None) is False

    async def test_read_fold_and_batch_drop_espn_from_swapped_twin_but_keep_markets(self):
        canonical = SimpleNamespace(
            id=100,
            home_team_name="Northside Owls",
            away_team_name="Southside Owls",
            home_team_id=11,
            away_team_id=22,
            home_score=61,
            away_score=69,
            win_probability_sources={"stat_model": {"value": 0.15}},
        )
        swapped_twin_sources = {
            "espn": {"value": 0.99},
            "kalshi": {"value": 0.12},
        }
        rows = [
            (
                100,
                "Northside Owls",
                "Southside Owls",
                canonical.win_probability_sources,
                1,
                False,
                11,
                22,
                61,
                69,
            ),
            (
                200,
                "Northside Owls",
                "Southside Owls",
                swapped_twin_sources,
                2,
                True,
                11,
                22,
                69,
                61,
            ),
        ]
        folded, _rev = await folded_probability_sources_with_revision(
            _FoldSession(rows), canonical
        )
        assert "espn" not in folded
        assert folded["kalshi"]["value"] == 0.12
        assert folded["stat_model"]["value"] == 0.15

        batch_rows = [
            (
                200,
                "Northside Owls",
                "Southside Owls",
                swapped_twin_sources,
                [f"{DUPLICATE_TAG_PREFIX}100"],
                None,
                None,
                11,
                22,
                69,
                61,
            )
        ]
        batch_folded = await folded_probability_sources_batch(
            _FoldSession(batch_rows), [canonical]
        )
        assert "espn" not in batch_folded[100]
        assert batch_folded[100]["kalshi"]["value"] == 0.12

    async def test_history_route_drops_swapped_twin_espn_and_score_but_keeps_market_lines(self):
        kickoff = datetime(2025, 11, 20, 20, 0, tzinfo=timezone.utc)
        t1 = datetime(2025, 11, 20, 20, 30, tzinfo=timezone.utc)
        t2 = datetime(2025, 11, 20, 21, 0, tzinfo=timezone.utc)
        t3 = datetime(2025, 11, 20, 21, 30, tzinfo=timezone.utc)
        completed = datetime(2025, 11, 20, 22, 0, tzinfo=timezone.utc)

        sport = SimpleNamespace(
            id=1,
            key="basketball_ncaab",
            group="Basketball",
            title="NCAAB",
        )
        canonical = SimpleNamespace(
            id=1001,
            sport_id=1,
            sport=sport,
            external_id="ext-1001",
            home_team="Northside Owls",
            away_team="Southside Owls",
            home_team_name="Northside Owls",
            away_team_name="Southside Owls",
            home_team_id=11,
            away_team_id=22,
            commence_time=kickoff,
            completed_at=completed,
            status="completed",
            home_score=61,
            away_score=69,
            opening_home_probability=None,
            opening_away_probability=None,
            opening_draw_probability=None,
            box_score_data=None,
            win_probability_sources={"stat_model": {"value": 0.05}},
        )
        twin = SimpleNamespace(
            id=1002,
            sport_id=1,
            home_team_name="Northside Owls",
            away_team_name="Southside Owls",
            home_team_id=11,
            away_team_id=22,
            home_score=69,
            away_score=61,
            event_tags=[f"{DUPLICATE_TAG_PREFIX}1001"],
            win_probability_sources={
                "espn": {"value": 0.99},
                "kalshi": {"value": 0.04},
            },
        )

        wp_snapshots = []
        for ts, p in ((t1, 0.45), (t2, 0.25), (t3, 0.05)):
            wp_snapshots.append(
                SimpleNamespace(
                    event_id=1001,
                    source="stat_model",
                    captured_at=ts,
                    home_win_probability=p,
                    away_win_probability=round(1.0 - p, 4),
                    draw_probability=None,
                    game_state=None,
                )
            )
        for ts, espn_p, kalshi_p in (
            (t1, 0.55, 0.42),
            (t2, 0.80, 0.22),
            (t3, 0.99, 0.04),
        ):
            wp_snapshots.append(
                SimpleNamespace(
                    event_id=1002,
                    source="espn",
                    captured_at=ts,
                    home_win_probability=espn_p,
                    away_win_probability=round(1.0 - espn_p, 4),
                    draw_probability=None,
                    game_state=None,
                )
            )
            wp_snapshots.append(
                SimpleNamespace(
                    event_id=1002,
                    source="kalshi",
                    captured_at=ts,
                    home_win_probability=kalshi_p,
                    away_win_probability=round(1.0 - kalshi_p, 4),
                    draw_probability=None,
                    game_state=None,
                )
            )
        score_snapshots = [
            SimpleNamespace(
                event_id=1002,
                captured_at=t3,
                home_score=69,
                away_score=61,
                source="espn",
            )
        ]

        session = _HistorySession(
            event=canonical,
            twin=twin,
            sport=sport,
            wp_snapshots=wp_snapshots,
            score_snapshots=score_snapshots,
        )
        payload = await get_event_odds_history(
            event_id=1001,
            hours=168,
            response=MagicMock(headers={}),
            db=session,
        )

        wp = payload["win_prob_history"]
        assert "stat_model" in wp
        assert "kalshi" in wp
        assert "espn" not in wp
        assert payload["score_history"] == []
        # Every remaining line moves downward with the kept row's own.
        assert wp["stat_model"][0]["home_probability"] > wp["stat_model"][-1]["home_probability"]
        assert wp["kalshi"][0]["home_probability"] > wp["kalshi"][-1]["home_probability"]

    def test_fingerprint_adds_key_only_when_swapped_twins_present(self):
        from app.services.finished_event_history import build_fingerprint

        event = SimpleNamespace(
            id=1001,
            status="completed",
            commence_time=datetime(2025, 11, 20, 20, 0, tzinfo=timezone.utc),
            completed_at=datetime(2025, 11, 20, 22, 0, tzinfo=timezone.utc),
            home_score=61,
            away_score=69,
            home_team_name="Northside Owls",
            away_team_name="Southside Owls",
            opening_home_probability=None,
            opening_away_probability=None,
            opening_draw_probability=None,
            win_probability_sources={"stat_model": {"value": 0.05}},
            box_score_data=None,
        )
        tables_fp = {"win_prob_snapshots": 1}
        fp_none = build_fingerprint(event, [], [1001], tables_fp)
        fp_empty = build_fingerprint(event, [], [1001], tables_fp, swapped_score_twins=set())
        assert fp_none == fp_empty
        assert "swapped_score_twins" not in fp_none

        fp_swapped = build_fingerprint(
            event, [], [1001, 1002], tables_fp, swapped_score_twins={1002}
        )
        assert fp_swapped["swapped_score_twins"] == [1002]

    async def test_stored_finished_chart_without_swapped_key_misses_and_rebuilds_clean(
        self, monkeypatch
    ):
        from app.services import finished_event_history as feh

        kickoff = datetime(2025, 11, 20, 20, 0, tzinfo=timezone.utc)
        t1 = datetime(2025, 11, 20, 20, 30, tzinfo=timezone.utc)
        t2 = datetime(2025, 11, 20, 21, 30, tzinfo=timezone.utc)
        completed = datetime(2025, 11, 20, 22, 0, tzinfo=timezone.utc)

        sport = SimpleNamespace(
            id=1, key="basketball_ncaab", group="Basketball", title="NCAAB"
        )
        canonical = SimpleNamespace(
            id=1001,
            sport_id=1,
            sport=sport,
            external_id="ext-1001",
            home_team="Northside Owls",
            away_team="Southside Owls",
            home_team_name="Northside Owls",
            away_team_name="Southside Owls",
            home_team_id=11,
            away_team_id=22,
            commence_time=kickoff,
            completed_at=completed,
            status="completed",
            home_score=61,
            away_score=69,
            opening_home_probability=None,
            opening_away_probability=None,
            opening_draw_probability=None,
            box_score_data=None,
            win_probability_sources={"stat_model": {"value": 0.05}},
        )
        twin = SimpleNamespace(
            id=1002,
            sport_id=1,
            home_team_name="Northside Owls",
            away_team_name="Southside Owls",
            home_team_id=11,
            away_team_id=22,
            home_score=69,
            away_score=61,
            event_tags=[f"{DUPLICATE_TAG_PREFIX}1001"],
            win_probability_sources={
                "espn": {"value": 0.99},
                "kalshi": {"value": 0.04},
            },
        )
        wp_snapshots = [
            SimpleNamespace(
                event_id=1001,
                source="stat_model",
                captured_at=t1,
                home_win_probability=0.45,
                away_win_probability=0.55,
                draw_probability=None,
                game_state=None,
            ),
            SimpleNamespace(
                event_id=1001,
                source="stat_model",
                captured_at=t2,
                home_win_probability=0.05,
                away_win_probability=0.95,
                draw_probability=None,
                game_state=None,
            ),
            SimpleNamespace(
                event_id=1002,
                source="espn",
                captured_at=t1,
                home_win_probability=0.55,
                away_win_probability=0.45,
                draw_probability=None,
                game_state=None,
            ),
            SimpleNamespace(
                event_id=1002,
                source="espn",
                captured_at=t2,
                home_win_probability=0.99,
                away_win_probability=0.01,
                draw_probability=None,
                game_state=None,
            ),
            SimpleNamespace(
                event_id=1002,
                source="kalshi",
                captured_at=t1,
                home_win_probability=0.42,
                away_win_probability=0.58,
                draw_probability=None,
                game_state=None,
            ),
            SimpleNamespace(
                event_id=1002,
                source="kalshi",
                captured_at=t2,
                home_win_probability=0.04,
                away_win_probability=0.96,
                draw_probability=None,
                game_state=None,
            ),
        ]

        tables_fp = {"win_prob_snapshots": 6}
        stale_fp = feh.build_fingerprint(canonical, [], [1001, 1002], tables_fp)
        assert "swapped_score_twins" not in stale_fp
        stale_stored = {
            "fingerprint": stale_fp,
            "payload": {
                "event_id": 1001,
                "win_prob_history": {
                    "espn": [{"timestamp": t2.isoformat(), "home_probability": 0.99}],
                },
            },
        }
        written: list[dict] = []

        async def _fake_tables_fp(_db, _eid, _sids):
            return tables_fp

        async def _fake_read_status(_db, _eid):
            return "hit", stale_stored

        async def _fake_write(_db, _eid, *, payload, fingerprint, **_kw):
            written.append({"payload": payload, "fingerprint": fingerprint})
            return {"status": "written"}

        monkeypatch.setattr(feh, "is_durable_bypassed", lambda: False)
        monkeypatch.setattr(feh, "durable_enabled", lambda: True)
        monkeypatch.setattr(feh, "session_supports_durable", lambda _db: True)
        monkeypatch.setattr(feh, "compute_small_tables_fingerprint", _fake_tables_fp)
        monkeypatch.setattr(feh, "read_finished_event_history_with_status", _fake_read_status)
        monkeypatch.setattr(feh, "write_finished_event_history", _fake_write)

        session = _HistorySession(
            event=canonical,
            twin=twin,
            sport=sport,
            wp_snapshots=wp_snapshots,
            score_snapshots=[],
        )
        payload = await get_event_odds_history(
            event_id=1001,
            hours=168,
            response=MagicMock(headers={}),
            db=session,
        )
        assert "espn" not in payload["win_prob_history"]
        assert "kalshi" in payload["win_prob_history"]
        assert len(written) == 1
        assert written[0]["fingerprint"]["swapped_score_twins"] == [1002]
        assert "espn" not in written[0]["payload"]["win_prob_history"]

    async def test_folded_twins_batch_postgres_and_portable_select_same_columns(self):
        events = [
            SimpleNamespace(id=100, home_team_name="A", away_team_name="B", win_probability_sources={}),
            SimpleNamespace(id=101, home_team_name="C", away_team_name="D", win_probability_sources={}),
        ]

        class _CaptureSession:
            def __init__(self, dialect_name):
                self.bind = SimpleNamespace(dialect=SimpleNamespace(name=dialect_name))
                self.stmts = []

            async def execute(self, stmt):
                self.stmts.append(stmt)
                return _Result([])

        pg_sess = _CaptureSession("postgresql")
        portable_sess = _CaptureSession("sqlite")
        await folded_probability_sources_batch(pg_sess, events)
        await folded_probability_sources_batch(portable_sess, events)

        assert len(pg_sess.stmts) == 1 and len(portable_sess.stmts) == 1
        pg_cols = [c.name for c in pg_sess.stmts[0].selected_columns]
        portable_cols = [c.name for c in portable_sess.stmts[0].selected_columns]
        assert pg_cols == portable_cols
        assert "home_score" in pg_cols and "away_score" in pg_cols

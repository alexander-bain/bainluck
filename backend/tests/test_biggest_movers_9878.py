"""Tests for #9878 Biggest Movers (Slice 1).

Covers all five failure-mode traps, the 5pp floor, deadline-family collapsing,
Call 217 lopsided-group & event diversity, 3-5 row bounds, deterministic own-data
reason derivation, zero LLM calls on the read path, licence gating (HELD default
on Discover & /api/containers/<slug>), and clean reader copy/URLs.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import Event, FuturesMarket, FuturesOddsSnapshot, FuturesOutcome, Sport, Team
from app.services.database import Base
from app.utils import biggest_movers as bm
from app.utils.grouping_licence_registry import is_kind_licensed
from app.utils.grouping_licences import detect_served_card_violation
from app.utils import roundup_containers as rc
from app.utils.roundup_containers import (
    ROUNDUP_PRODUCERS,
    RoundupMembers,
    RoundupRefusal,
    _register_builtin_producers,
    compose_roundup_container,
    compose_roundup_feed_item,
    evaluate_roundup_producer,
    serve_roundup,
)
from tests.lib_movement_cards import series

NOW = datetime(2025, 12, 10, 15, 0, tzinfo=timezone.utc)
START_24H = NOW - timedelta(hours=24)
START_7D = NOW - timedelta(days=7)
START_30D = NOW - timedelta(days=30)
LONG_LISTED = NOW - timedelta(days=45)
FUTURE_CLOSE = NOW + timedelta(days=60)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bm, "_now", lambda: NOW)


def _obs(
    at: datetime,
    prob: float,
    *,
    basis: str = "blend",
    sources: tuple[str, ...] = ("kalshi", "polymarket"),
    is_vigged: bool = False,
    de_vigged: bool = True,
    valid_until: datetime | None = None,
    reverted_within_1h: bool = False,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "observed_at": at,
        "probability": prob,
        "basis": basis,
        "sources": list(sources),
        "is_vigged": is_vigged,
        "de_vigged": de_vigged,
    }
    if valid_until is not None:
        out["valid_until"] = valid_until
    if reverted_within_1h:
        out["reverted_within_1h"] = True
    return out


def _open_market(
    market_id: int,
    name: str,
    start_prob: float,
    now_prob: float,
    *,
    league: str,
    category: str = "sports",
    event_id: int | None = None,
    created_at: datetime = LONG_LISTED,
    resolution_date: datetime = FUTURE_CLOSE,
    start_at: datetime = START_24H,
    now_at: datetime | None = None,
    basis: str = "blend",
    sources: tuple[str, ...] = ("kalshi", "polymarket"),
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": market_id,
        "name": name,
        "category": category,
        "league": league,
        "event_id": event_id,
        "status": "open",
        "settled_at": None,
        "prices_withheld": False,
        "created_at": created_at,
        "resolution_date": resolution_date,
        "outcome_name": "Yes",
        "start_observation": _obs(start_at, start_prob, basis=basis, sources=sources),
        "now_observation": _obs(now_at or (NOW - timedelta(minutes=10)), now_prob, basis=basis, sources=sources),
    }
    if extra:
        row.update(extra)
    return row


def _diverse_baseline_markets(start_at: datetime = START_24H) -> list[dict[str, Any]]:
    """Four clean diverse markets using made-up entities & distinct leagues."""
    return [
        _open_market(
            101,
            "Mara Quill wins the Silver Reel Award",
            0.22,
            0.35,
            league="Awards",
            category="entertainment",
            start_at=start_at,
        ),
        _open_market(
            102,
            "Port City 88ers reach the Pro Cup Final",
            0.41,
            0.52,
            league="PBL",
            category="sports",
            event_id=9001,
            start_at=start_at,
        ),
        _open_market(
            103,
            "Riverhawks finish top of the Ice Table",
            0.33,
            0.24,
            league="PIHL",
            category="sports",
            event_id=9002,
            start_at=start_at,
        ),
        _open_market(
            104,
            "North Bay rainfall tops 4 inches in December",
            0.58,
            0.66,
            league="Weather",
            category="weather",
            start_at=start_at,
        ),
    ]


class TestBiggestMoversDefinitionsAndLicences:
    def test_definitions_and_producers_registered_as_held_kind(self) -> None:
        _register_builtin_producers()
        assert bm.BIGGEST_MOVERS_KIND == "biggest_movers"
        assert bm.BIGGEST_MOVERS_RELATIONS == ("movement", "same_window")
        assert bm.BIGGEST_MOVERS_FORM_ID == "leader_bars"
        assert bm.MIN_MOVE_POINTS == 5
        assert bm.MIN_ROWS == 3
        assert bm.MAX_ROWS == 5
        assert set(bm.BIGGEST_MOVERS_BY_WINDOW.keys()) == {"today", "this_week", "this_month"}

        for slug in (
            "biggest-movers-today",
            "biggest-movers-this-week",
            "biggest-movers-this-month",
        ):
            assert slug in ROUNDUP_PRODUCERS
            prod = ROUNDUP_PRODUCERS[slug]
            assert prod.kind == "roundup"
            assert prod.membership == "biggest_movers"
            assert prod.relations == ("movement", "same_window")
            assert prod.level == "member"
            assert "machinery" not in (prod.destination_href or "")
            assert prod.enabled is not None and prod.enabled() is False

        assert is_kind_licensed("biggest_movers") is False
        assert bm.biggest_movers_licensed() is False

    def test_importing_biggest_movers_first_registers_all_three_producers_and_missing_attr_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Breaking the cycle keeps registration order-independent; missing builtin attrs fail loudly."""
        code = (
            "import app.utils.biggest_movers; "
            "from app.utils.roundup_containers import ROUNDUP_PRODUCERS; "
            "expected = {'biggest-movers-today', 'biggest-movers-this-week', 'biggest-movers-this-month'}; "
            "assert expected <= set(ROUNDUP_PRODUCERS), sorted(set(ROUNDUP_PRODUCERS) & expected)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert result.returncode == 0, result.stderr

        monkeypatch.setitem(
            rc._BUILTIN_SLUG_TO_MODULE_ATTR,
            "missing-biggest-movers-attr",
            ("app.utils.biggest_movers", "NONEXISTENT_PRODUCER_ATTR"),
        )
        with pytest.raises(RuntimeError, match="NONEXISTENT_PRODUCER_ATTR"):
            _register_builtin_producers()


class TestFiveExclusionTraps:
    def test_trap_1_excludes_raw_vigged_and_changed_basis_or_source_set(self) -> None:
        """#1844 / #4257: mismatched basis, dropped source, or raw vigged odds must be excluded."""
        diag: dict[str, Any] = {}
        markets = _diverse_baseline_markets()
        markets.extend(
            [
                # Vigged sportsbook start vs de-vigged blend now (#1844 pattern)
                {
                    **_open_market(201, "Raw Vigged Trap City wins title", 0.30, 0.50, league="Apex"),
                    "start_observation": _obs(
                        START_24H, 0.30, basis="raw_vigged", sources=("book_alpha",), is_vigged=True, de_vigged=False
                    ),
                    "now_observation": _obs(
                        NOW - timedelta(minutes=10), 0.50, basis="blend", sources=("book_alpha", "kalshi")
                    ),
                },
                # Basis changed from multi-venue blend to single venue
                {
                    **_open_market(202, "Single Source Fallback Corp ships widget", 0.25, 0.60, league="Tech"),
                    "start_observation": _obs(START_24H, 0.25, basis="blend", sources=("kalshi", "polymarket")),
                    "now_observation": _obs(
                        NOW - timedelta(minutes=10), 0.60, basis="single_kalshi", sources=("kalshi",)
                    ),
                },
                # Different single venue from start to now
                {
                    **_open_market(203, "Venue Swap Harbor opens ferry", 0.20, 0.55, league="Civic"),
                    "start_observation": _obs(START_24H, 0.20, basis="single_kalshi", sources=("kalshi",)),
                    "now_observation": _obs(
                        NOW - timedelta(minutes=10), 0.55, basis="single_polymarket", sources=("polymarket",)
                    ),
                },
            ]
        )

        res = bm.select_biggest_movers(markets, window_key="today", now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        selected_ids = {r["market_id"] for r in res.rows}
        assert {201, 202, 203}.isdisjoint(selected_ids)
        assert diag["trap_counts"]["basis_or_source_changed"] == 3

    def test_trap_2_excludes_settled_closed_and_open_kalshi_with_verdict(self) -> None:
        """#1540: closed, resolved, past-resolution-date, or Kalshi open-with-verdict markets excluded."""
        diag: dict[str, Any] = {}
        markets = _diverse_baseline_markets()
        markets.extend(
            [
                _open_market(
                    211, "Resolved Derby Entry", 0.40, 0.99, league="Derby", extra={"status": "resolved", "settled_at": NOW - timedelta(hours=2)}
                ),
                _open_market(
                    212, "Past Close Scheduled Event", 0.35, 0.90, league="Track", resolution_date=NOW - timedelta(minutes=30)
                ),
                # Kalshi open row still carrying winner/resolution_source verdict (#1540)
                _open_market(
                    213,
                    "Kalshi Verdict Carrying Market",
                    0.45,
                    0.99,
                    league="Chess",
                    extra={
                        "status": "open",
                        "outcomes": [{"id": 1, "name": "Yes", "is_winner": True, "resolution_source": "kalshi_settled"}],
                    },
                ),
                _open_market(
                    214,
                    "Metadata Determined Market",
                    0.30,
                    0.85,
                    league="Sailing",
                    extra={"status": "open", "market_metadata": {"determined": True, "result": "yes"}},
                ),
                # Effectively decided dead/certain legs (rendered 0% or 100%)
                _open_market(215, "Effectively Zero Dead Leg", 0.23, 0.0005, league="Rowing"),
                _open_market(216, "Effectively Certain Leg", 0.82, 0.998, league="Golf"),
            ]
        )

        res = bm.select_biggest_movers(markets, window_key="today", now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        selected_ids = {r["market_id"] for r in res.rows}
        assert {211, 212, 213, 214, 215, 216}.isdisjoint(selected_ids)
        assert diag["trap_counts"]["settled_or_closed"] == 6

    def test_trap_3_excludes_missing_observation_near_window_start(self) -> None:
        """Missing point near start of window (e.g. gap beyond +/-6h tolerance for today) is excluded."""
        diag: dict[str, Any] = {}
        markets = _diverse_baseline_markets()
        markets.append(
            {
                "id": 221,
                "name": "Gapped Observation Market",
                "category": "tech",
                "league": "Compute",
                "status": "open",
                "settled_at": None,
                "prices_withheld": False,
                "created_at": LONG_LISTED,
                "resolution_date": FUTURE_CLOSE,
                "outcome_name": "Yes",
                "observations": [
                    # 4 days before window start, no valid_until covering 24h ago
                    _obs(NOW - timedelta(days=5), 0.15),
                    _obs(NOW - timedelta(hours=2), 0.65),
                ],
            }
        )

        res = bm.select_biggest_movers(markets, window_key="today", now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        assert 221 not in {r["market_id"] for r in res.rows}
        assert diag["trap_counts"]["missing_window_start_observation"] == 1

    def test_trap_4_excludes_market_first_listed_inside_window(self) -> None:
        """Markets created after window_start cannot count as window movers."""
        diag: dict[str, Any] = {}
        markets = _diverse_baseline_markets(start_at=START_7D)
        markets.append(
            _open_market(
                231,
                "Freshly Listed Market",
                0.20,
                0.65,
                league="FreshLeague",
                created_at=NOW - timedelta(days=2),
                start_at=NOW - timedelta(days=2),
            )
        )

        res = bm.select_biggest_movers(markets, window_key="this_week", now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        assert 231 not in {r["market_id"] for r in res.rows}
        assert diag["trap_counts"]["listed_inside_window"] == 1

    def test_trap_5_excludes_transient_venue_correction_within_one_hour(self) -> None:
        """#10621: transient spike that corrects back within 1 hour is rejected."""
        diag: dict[str, Any] = {}
        markets = _diverse_baseline_markets()
        markets.append(
            {
                "id": 241,
                "name": "Transient Glitch Harborside",
                "category": "politics",
                "league": "Local",
                "status": "open",
                "settled_at": None,
                "prices_withheld": False,
                "created_at": LONG_LISTED,
                "resolution_date": FUTURE_CLOSE,
                "outcome_name": "Yes",
                "observations": [
                    _obs(START_24H - timedelta(hours=1), 0.35),
                    # Bad tick at window start jumps +30pp, then venue corrects back in 25 min
                    _obs(START_24H, 0.65),
                    _obs(START_24H + timedelta(minutes=25), 0.35),
                    _obs(NOW - timedelta(minutes=15), 0.36),
                ],
            }
        )

        res = bm.select_biggest_movers(markets, window_key="today", now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        assert 241 not in {r["market_id"] for r in res.rows}
        assert diag["trap_counts"]["transient_venue_correction"] == 1


class TestSizeDeadlineVarietyAndReasons:
    def test_five_point_floor_and_three_to_five_row_bounds(self) -> None:
        """Moves <5pp are excluded; <3 qualifiers refuses; >5 trims to 5."""
        markets = _diverse_baseline_markets()
        markets.append(
            _open_market(301, "Small Move Harbor", 0.40, 0.449, league="Nautical")
        )
        # 4 baseline qualify; 301 excluded; 302 & 303 bring pool to 6 -> capped at 5
        markets.append(_open_market(302, "Tidal Surge Index", 0.20, 0.38, league="Science"))
        markets.append(_open_market(303, "Pinewood Derby Final", 0.60, 0.42, league="Racing"))

        diag: dict[str, Any] = {}
        res = bm.select_biggest_movers(markets, window_key="today", now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        assert diag["trap_counts"]["below_min_move"] == 1
        assert len(res.rows) == 5
        assert 301 not in {r["market_id"] for r in res.rows}
        assert all(abs(r["delta_points"]) >= 5 for r in res.rows)

        too_few = bm.select_biggest_movers(markets[:2], window_key="today", now=NOW)
        assert isinstance(too_few, RoundupRefusal)

    def test_collapses_deadlines_and_prevents_one_league_or_event_filling_list(self) -> None:
        """Multi-deadline families keep biggest move; one league/event never fills the list."""
        diag: dict[str, Any] = {}
        markets = [
            # Multi-deadline family: same subject before Mar vs before Sep 2026
            _open_market(401, "NovaSat launches before March 2026?", 0.30, 0.42, league="Space"),
            _open_market(402, "NovaSat launches before September 2026?", 0.35, 0.59, league="Space"),
            # One league ("PBL") with 4 candidates and shared event_id on 2 of them
            _open_market(403, "Team A wins title", 0.20, 0.40, league="PBL", event_id=777),
            _open_market(404, "Team B wins title", 0.25, 0.44, league="PBL", event_id=777),
            _open_market(405, "Team C makes finals", 0.30, 0.46, league="PBL", event_id=778),
            _open_market(406, "Team D wins opener", 0.35, 0.49, league="PBL", event_id=779),
            # Diverse alternatives
            _open_market(407, "Riverhawks finish top of Ice Table", 0.40, 0.28, league="PIHL", event_id=880),
            _open_market(408, "Central Basin snowfall hits 12 inches", 0.22, 0.33, league="Weather"),
            _open_market(409, "Golden Mask Best Picture winner", 0.15, 0.24, league="Awards"),
        ]

        res = bm.select_biggest_movers(markets, window_key="today", now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        ids = [r["market_id"] for r in res.rows]
        # Deadline family collapsed: only 402 (+24pp) kept, not 401 (+12pp)
        assert 402 in ids and 401 not in ids
        assert diag["trap_counts"]["collapsed_deadline_duplicate"] == 1
        # Event 777 appears at most once; PBL cannot hold > len // 2
        event_ids = [r["event_id"] for r in res.rows if r.get("event_id") is not None]
        assert len(event_ids) == len(set(event_ids))
        pbl_count = sum(1 for r in res.rows if r["league"] == "PBL")
        assert pbl_count <= len(res.rows) // 2

        # If ONLY one league exists, refuse rather than letting it fill the list
        one_league_only = [
            _open_market(451, "Club One", 0.20, 0.35, league="PBL"),
            _open_market(452, "Club Two", 0.25, 0.40, league="PBL"),
            _open_market(453, "Club Three", 0.30, 0.45, league="PBL"),
        ]
        refused = bm.select_biggest_movers(one_league_only, window_key="today", now=NOW)
        assert isinstance(refused, RoundupRefusal)

    def test_deterministic_own_data_reasons_and_omission(self) -> None:
        """Reasons cite only finished linked game or settled related market inside window."""
        markets = _diverse_baseline_markets()
        # 102 has event_id=9001; give 101 a related settled market; 103 an old game outside window; 104 nothing.
        markets[0]["group_id"] = "grp:silver-reel"
        linked_events = [
            {
                "id": 9001,
                "status": "completed",
                "away_team_name": "Port City 88ers",
                "home_team_name": "Bayview Anchors",
                "away_score": 108,
                "home_score": 99,
                "completed_at": NOW - timedelta(hours=6),
            },
            {
                "id": 9002,
                "status": "completed",
                "away_team_name": "Riverhawks",
                "home_team_name": "Glacier Bears",
                "away_score": 4,
                "home_score": 1,
                # Finished 3 days ago -> outside "today" window
                "completed_at": NOW - timedelta(days=3),
            },
        ]
        related_markets = [
            {
                "id": 999,
                "name": "Critics Guild Lead Award",
                "status": "resolved",
                "settled_at": NOW - timedelta(hours=4),
                "group_id": "grp:silver-reel",
                "winning_outcome": "Mara Quill",
            }
        ]

        res = bm.select_biggest_movers(
            markets,
            window_key="today",
            now=NOW,
            linked_events=linked_events,
            related_markets=related_markets,
        )
        assert isinstance(res, RoundupMembers)
        by_id = {r["market_id"]: r for r in res.rows}
        assert by_id[102]["reason"] == "Port City 88ers beat Bayview Anchors 108-99."
        assert by_id[101]["reason"] == "Related market Critics Guild Lead Award settled Mara Quill."
        assert "reason" not in by_id[103]
        assert "reason" not in by_id[104]


class TestZeroLlmLicenceGateAndCleanCopy:
    def test_biggest_movers_module_has_zero_llm_imports_or_calls(self) -> None:
        source_path = Path(bm.__file__).resolve()
        tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        banned_fragments = ("openai", "llm_", "model_router", "anthropic")
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not any(b in alias.name.lower() for b in banned_fragments), alias.name
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").lower()
                assert not any(b in mod for b in banned_fragments), mod

    @pytest.mark.asyncio
    async def test_held_licence_hides_from_discover_and_container_route_and_clean_when_licensed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _register_builtin_producers()
        prod = ROUNDUP_PRODUCERS["biggest-movers-today"]
        fixture_db = {"markets": _diverse_baseline_markets()}

        # Default HELD: evaluate_roundup_producer yields nothing; serve_roundup 404s.
        card, cont = await evaluate_roundup_producer(prod, fixture_db)
        assert card is None and cont is None
        with pytest.raises(HTTPException) as exc:
            await serve_roundup("biggest-movers-today", fixture_db)
        assert exc.value.status_code == 404

        # Simulated licensed evaluation: valid card & container with clean copy & URLs.
        monkeypatch.setattr(bm, "is_kind_licensed", lambda kind: kind == "biggest_movers")
        assert prod.enabled() is True
        members = await bm.produce_biggest_movers("today", fixture_db, now=NOW)
        assert isinstance(members, RoundupMembers)
        feed_item = compose_roundup_feed_item(prod, members)
        container = compose_roundup_container(prod, members)
        assert feed_item is not None and container is not None

        assert feed_item["data"]["collection_ref"]["href"] == "/containers/biggest-movers-today"
        assert "machinery" not in feed_item["data"]["collection_ref"]["href"]
        assert detect_served_card_violation(feed_item) is None

        # Verify reader copy rules across card and container.
        for text in (
            feed_item["data"]["title"],
            members.count_line or "",
            container["subtitle"] or "",
            members.footer or "",
        ):
            assert not bm._FORBIDDEN_READER_COPY_RE.search(text), text
        assert "collection" in (members.count_line or "").lower()

    @pytest.mark.asyncio
    async def test_no_llm_call_executed_during_produce(self, monkeypatch: pytest.MonkeyPatch) -> None:
        llm_spy = AsyncMock(side_effect=AssertionError("LLM must never run on Biggest Movers read path"))
        monkeypatch.setattr("app.services.llm_models.get_openai_client", llm_spy, raising=False)
        res = await bm.produce_biggest_movers(
            "this_month", {"markets": _diverse_baseline_markets(start_at=START_30D)}, now=NOW
        )
        assert isinstance(res, RoundupMembers)
        llm_spy.assert_not_awaited()

    def test_row_display_label_non_yes_outcome_has_no_em_dash_or_forbidden_copy(self) -> None:
        label = bm._row_display_label(
            {"name": "Pro Cup Winner", "outcome_name": "Port City 88ers"}
        )
        assert label == "Port City 88ers: Pro Cup Winner"
        assert "\u2014" not in label
        assert "\u2013" not in label
        assert not bm._FORBIDDEN_READER_COPY_RE.search(label)


class TestCheckerRegressionGuards:
    def test_absent_basis_and_sources_cannot_match_or_fabricate_blend(self) -> None:
        """Checker finding 1a: missing basis and missing sources never pass Trap 1."""
        diag: dict[str, Any] = {}
        markets = _diverse_baseline_markets()
        markets.extend(
            [
                {
                    "id": 9101,
                    "name": "Missing Basis and Sources Move",
                    "category": "politics",
                    "league": "Federal",
                    "status": "open",
                    "settled_at": None,
                    "created_at": LONG_LISTED,
                    "resolution_date": FUTURE_CLOSE,
                    "outcome_name": "Yes",
                    "start_observation": {"observed_at": START_24H, "probability": 0.31},
                    "now_observation": {
                        "observed_at": NOW - timedelta(minutes=10),
                        "probability": 0.46,
                    },
                },
                {
                    "id": 9102,
                    "name": "Missing Sources Only Move",
                    "category": "tech",
                    "league": "Cloud",
                    "status": "open",
                    "settled_at": None,
                    "created_at": LONG_LISTED,
                    "resolution_date": FUTURE_CLOSE,
                    "outcome_name": "Yes",
                    "start_observation": {
                        "observed_at": START_24H,
                        "probability": 0.31,
                        "basis": "blend",
                    },
                    "now_observation": {
                        "observed_at": NOW - timedelta(minutes=10),
                        "probability": 0.46,
                        "basis": "blend",
                    },
                },
                {
                    "id": 9103,
                    "name": "Missing Basis Only Move",
                    "category": "economics",
                    "league": "Macro",
                    "status": "open",
                    "settled_at": None,
                    "created_at": LONG_LISTED,
                    "resolution_date": FUTURE_CLOSE,
                    "outcome_name": "Yes",
                    "start_observation": {
                        "observed_at": START_24H,
                        "probability": 0.31,
                        "sources": ["kalshi"],
                    },
                    "now_observation": {
                        "observed_at": NOW - timedelta(minutes=10),
                        "probability": 0.46,
                        "sources": ["kalshi"],
                    },
                },
            ]
        )

        res = bm.select_biggest_movers(markets, window_key="today", now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        kept_ids = {r["market_id"] for r in res.rows}
        assert not ({9101, 9102, 9103} & kept_ids)
        assert diag["trap_counts"]["basis_or_source_changed"] == 3

    def test_snapshot_series_devigs_strictly_within_target_markets_own_outcomes(self) -> None:
        """Checker finding 1b: unrelated market outcomes in shared snapshot pool do not pollute de-vig."""
        mkt_a = SimpleNamespace(
            id=501,
            mutually_exclusive=True,
            outcomes=[
                SimpleNamespace(id=5011, name="Alpha Side", current_probability=0.50),
                SimpleNamespace(id=5012, name="Beta Side", current_probability=0.50),
            ],
        )

        t0 = START_24H
        t1 = NOW - timedelta(minutes=15)
        shared_pool = {
            5011: [
                SimpleNamespace(captured_at=t0, probability=0.52, bookmaker="book_alpha", valid_until=None),
                SimpleNamespace(captured_at=t1, probability=0.52, bookmaker="book_alpha", valid_until=None),
            ],
            5012: [
                SimpleNamespace(captured_at=t0, probability=0.52, bookmaker="book_alpha", valid_until=None),
                SimpleNamespace(captured_at=t1, probability=0.52, bookmaker="book_alpha", valid_until=None),
            ],
            # Unrelated market B outcomes from the same bookmaker with sharp asymmetric shifts
            6011: [
                SimpleNamespace(captured_at=t0, probability=0.95, bookmaker="book_alpha", valid_until=None),
                SimpleNamespace(captured_at=t1, probability=0.20, bookmaker="book_alpha", valid_until=None),
            ],
            6012: [
                SimpleNamespace(captured_at=t0, probability=0.10, bookmaker="book_alpha", valid_until=None),
                SimpleNamespace(captured_at=t1, probability=0.90, bookmaker="book_alpha", valid_until=None),
            ],
        }

        obs = series(mkt_a, shared_pool, start=t0)
        assert len(obs) == 2
        assert obs[0]["probability"] == pytest.approx(0.50)
        assert obs[1]["probability"] == pytest.approx(0.50)
        assert obs[0]["is_vigged"] is False

        # When mkt_a lacks its second outcome on book_alpha, unrelated outcome 6012 must NOT
        # satisfy full-column coverage.
        partial_pool = {k: v for k, v in shared_pool.items() if k != 5012}
        obs_partial = series(mkt_a, partial_pool, start=t0)
        assert len(obs_partial) == 2
        assert all(row["is_vigged"] is True for row in obs_partial)

    @pytest.mark.parametrize(
        ("window_key", "win_start"),
        [
            ("today", START_24H),
            ("this_week", START_7D),
            ("this_month", START_30D),
        ],
    )
    def test_trap_5_rejects_smooth_15m_bump_40_44_48_44_40_in_all_windows(
        self, window_key: str, win_start: datetime
    ) -> None:
        """Checker finding 5: 40 -> 44 -> 48 -> 44 -> 40 at 15m steps with peak at start is excluded in all 3 windows."""
        diag: dict[str, Any] = {}
        markets = _diverse_baseline_markets(start_at=win_start)
        markets.append(
            {
                "id": 9201,
                "name": "Gradual One-Hour Peak Harbor",
                "category": "politics",
                "league": "Civic",
                "status": "open",
                "settled_at": None,
                "created_at": LONG_LISTED,
                "resolution_date": FUTURE_CLOSE,
                "outcome_name": "Yes",
                "observations": [
                    _obs(win_start - timedelta(minutes=30), 0.40),
                    _obs(win_start - timedelta(minutes=15), 0.44),
                    _obs(win_start, 0.48),
                    _obs(win_start + timedelta(minutes=15), 0.44),
                    _obs(win_start + timedelta(minutes=30), 0.40),
                    _obs(NOW - timedelta(minutes=15), 0.40),
                ],
            }
        )

        res = bm.select_biggest_movers(markets, window_key=window_key, now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        assert 9201 not in {r["market_id"] for r in res.rows}
        assert diag["trap_counts"]["transient_venue_correction"] == 1

    def test_one_bad_row_isolated_for_nonnumeric_market_and_event_ids(self) -> None:
        """Checker finding 7: nonnumeric market ID or linked event ID never crashes healthy rows."""
        baseline = _diverse_baseline_markets()[:3]
        baseline[1]["event_id"] = 9001

        malformed_market = {
            **_open_market(999, "Corrupt Id Market", 0.20, 0.50, league="Space"),
            "id": "not-a-number",
            "market_id": "not-a-number",
        }
        malformed_event_market = _open_market(
            109,
            "Event Id Bad String Market",
            0.25,
            0.40,
            league="Civic",
            extra={"event_id": "bad-ev-id"},
        )

        linked_events = [
            {"id": "nonnumeric-event", "status": "completed", "updated_at": NOW - timedelta(hours=1)},
            {
                "id": 9001,
                "status": "final",
                "home_team_name": "Port City 88ers",
                "away_team_name": "Harbor Blues",
                "home_score": 4,
                "away_score": 1,
                "completed_at": NOW - timedelta(hours=2),
            },
        ]
        related_markets = [
            {"id": "bad-rel-id", "status": "settled", "settled_at": NOW - timedelta(hours=1), "event_id": 9001},
        ]

        res = bm.select_biggest_movers(
            [*baseline, malformed_market, malformed_event_market],
            window_key="today",
            now=NOW,
            linked_events=linked_events,
            related_markets=related_markets,
        )
        assert isinstance(res, RoundupMembers)
        row_ids = {r["market_id"] for r in res.rows}
        assert {101, 102, 103} <= row_ids
        pbl_row = next(r for r in res.rows if r["market_id"] == 102)
        assert pbl_row["reason"] == "Port City 88ers beat Harbor Blues 4-1."

    def test_a_row_that_cannot_be_read_costs_no_other_its_place(self) -> None:
        """A volume that is no number is met only when the rows are put in order (gotcha 42)."""
        healthy = _diverse_baseline_markets()[:3]
        bad = _open_market(
            777,
            "Port Ellery tram opens this winter",
            0.20,
            0.50,
            league="Civic",
            extra={"liquidity": None, "volume_24h": "a lot", "volume": None},
        )
        res = bm.select_biggest_movers([*healthy, bad], window_key="today", now=NOW)
        assert isinstance(res, RoundupMembers)
        assert {r["market_id"] for r in res.rows} == {101, 102, 103}

    def test_a_row_says_no_other_number_than_its_page(self) -> None:
        """The readings say 44%, and the market's page prints 47%."""
        told = _open_market(
            778, "Port Ellery tram opens this winter", 0.30, 0.44, league="Civic"
        )
        for percent, trapped in ((44, 0), (47, 1)):
            diag: dict[str, Any] = {}
            res = bm.select_biggest_movers(
                [*_diverse_baseline_markets()[:3], {**told, "page_percent": percent}],
                window_key="today",
                now=NOW,
                diagnostics=diag,
            )
            assert diag["trap_counts"]["another_number_on_the_page"] == trapped
            assert (778 in {r["market_id"] for r in res.rows}) is not bool(trapped)

    def test_reader_text_excludes_forbidden_question_em_dash_and_venue_names_everywhere(self) -> None:
        """Checker finding 8: copy bans exclude question, em dash, and venue names from name, label, and reason."""
        baseline = _diverse_baseline_markets()[:3]
        baseline[0]["group_id"] = "grp:reel"
        bad_question = _open_market(
            9301,
            "Will this question \u2014 trigger a drop?",
            0.20,
            0.65,
            league="Media",
        )
        bad_venue = _open_market(
            9302,
            "Kalshi contract shifts higher on turnout",
            0.20,
            0.62,
            league="Civic",
        )
        bad_related = {
            "id": 9401,
            "name": "Polymarket primary turnout market",
            "status": "settled",
            "settled_at": NOW - timedelta(hours=3),
            "group_id": "grp:reel",
            "winning_outcome": "Yes",
        }

        res = bm.select_biggest_movers(
            [*baseline, bad_question, bad_venue],
            window_key="today",
            now=NOW,
            related_markets=[bad_related],
        )
        assert isinstance(res, RoundupMembers)
        returned_ids = {r["market_id"] for r in res.rows}
        assert 9301 not in returned_ids
        assert 9302 not in returned_ids
        for row in res.rows:
            for field in ("name", "label", "reason"):
                val = str(row.get(field) or "")
                assert not bm._FORBIDDEN_READER_COPY_RE.search(val), f"{field}: {val!r}"
        reel_row = next(r for r in res.rows if r["market_id"] == 101)
        assert "reason" not in reel_row

    @pytest.mark.asyncio
    async def test_weekly_and_monthly_shortlist_by_own_window_and_bound_snapshots_per_outcome(
        self,
    ) -> None:
        """Checker finding 9: weekly/monthly shortlist ignores daily top-120 bottleneck and never truncates at 15k."""

        @compiles(JSONB, "sqlite")
        def _compile_jsonb_sqlite(_type, _compiler, **_kw):
            return "JSON"

        class _SyncBackedAsyncSession(AsyncSession):
            def __init__(self, sync_session: Session) -> None:
                self._sync = sync_session
                self.queries = 0

            async def execute(self, statement, *args, **kwargs):
                self.queries += 1
                statement.compile(dialect=postgresql.dialect())
                return self._sync.execute(statement, *args, **kwargs)

        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(
            engine,
            tables=[
                Sport.__table__,
                Team.__table__,
                Event.__table__,
                FuturesMarket.__table__,
                FuturesOutcome.__table__,
                FuturesOddsSnapshot.__table__,
            ],
        )

        leagues = ["L_A", "L_B", "L_C", "L_D"]
        with Session(engine) as sync_db:
            # 125 daily-noisy markets with high max_movement_24h & high volume, but 0 net 7d/30d move.
            for idx in range(1, 126):
                mkt = FuturesMarket(
                    id=idx,
                    source="kalshi",
                    external_id=f"EXT-{idx}",
                    name=f"Daily Noise Market {idx}",
                    category="sports",
                    llm_league=f"Noise_{idx}",
                    status="open",
                    settled_at=None,
                    created_at=LONG_LISTED,
                    resolution_date=FUTURE_CLOSE,
                    volume=50_000,
                    volume_24h=25_000,
                    max_movement_24h=0.25,
                    mutually_exclusive=True,
                )
                sync_db.add(mkt)
                out = FuturesOutcome(
                    id=idx * 10 + 1,
                    market_id=idx,
                    external_id=f"OUT-{idx}",
                    name="Yes",
                    current_probability=0.50,
                )
                sync_db.add(out)
                # Same start prob at 30d/7d and now -> 0 net weekly/monthly move,
                # plus extra dense ticks on the very first outcome (over the old 80-row cap)
                # to prove later outcomes still retain their endpoints.
                snap_times = [START_30D, START_7D, NOW - timedelta(minutes=15)]
                if idx == 1:
                    snap_times.extend(
                        [START_30D + timedelta(hours=h) for h in range(1, 120)]
                    )
                for cap_at in snap_times:
                    sync_db.add(
                        FuturesOddsSnapshot(
                            outcome_id=out.id,
                            bookmaker="kalshi",
                            probability=0.50,
                            captured_at=cap_at,
                        )
                    )

            # 4 genuine multi-day movers OUTSIDE the top-120 daily shortlist (max_movement_24h=0, tiny volume).
            for offset, (mid, league_name, p_start, p_now) in enumerate(
                [
                    (501, leagues[0], 0.20, 0.55),
                    (502, leagues[1], 0.30, 0.62),
                    (503, leagues[2], 0.70, 0.42),
                    (504, leagues[3], 0.15, 0.38),
                ],
                start=1,
            ):
                mkt = FuturesMarket(
                    id=mid,
                    source="kalshi",
                    external_id=f"REAL-{mid}",
                    name=f"Genuine Multi-Day Mover {offset}",
                    category="general",
                    llm_league=league_name,
                    status="open",
                    settled_at=None,
                    created_at=LONG_LISTED,
                    resolution_date=FUTURE_CLOSE,
                    volume=50,
                    volume_24h=5,
                    max_movement_24h=0.0,
                    mutually_exclusive=True,
                )
                sync_db.add(mkt)
                out = FuturesOutcome(
                    id=mid * 10 + 1,
                    market_id=mid,
                    external_id=f"OUT-{mid}",
                    name="Yes",
                    current_probability=p_now,
                )
                sync_db.add(out)
                for cap_at, prob in (
                    (START_30D, p_start),
                    (START_7D, p_start),
                    (NOW - timedelta(hours=2), p_now),
                    (NOW - timedelta(minutes=15), p_now),
                ):
                    sync_db.add(
                        FuturesOddsSnapshot(
                            outcome_id=out.id,
                            bookmaker="kalshi",
                            probability=prob,
                            captured_at=cap_at,
                        )
                    )
            sync_db.commit()

            for window_key in ("this_week", "this_month"):
                db = _SyncBackedAsyncSession(sync_db)
                res = await bm.produce_biggest_movers(window_key, db, now=NOW)
                assert isinstance(res, RoundupMembers), f"{window_key} got {res!r}"
                assert {501, 502, 503, 504}.issubset({r["market_id"] for r in res.rows})
                # One of them asks what another venue has settled.
                assert db.queries <= 7
        engine.dispose()

    def test_nonfinite_linked_event_id_isolated_from_healthy_rows(self) -> None:
        """Checker re-read 1: inf/nan linked event ID never raises OverflowError or aborts healthy rows."""
        baseline = _diverse_baseline_markets()[:3]
        baseline[1]["event_id"] = 9001
        linked_events = [
            {"id": float("inf"), "status": "completed", "updated_at": NOW - timedelta(hours=1)},
            {"id": float("nan"), "status": "final", "updated_at": NOW - timedelta(hours=1)},
            {
                "id": 9001,
                "status": "final",
                "home_team_name": "Port City 88ers",
                "away_team_name": "Harbor Blues",
                "home_score": 3,
                "away_score": 2,
                "completed_at": NOW - timedelta(hours=2),
            },
        ]
        res = bm.select_biggest_movers(
            baseline,
            window_key="today",
            now=NOW,
            linked_events=linked_events,
        )
        assert isinstance(res, RoundupMembers)
        assert {r["market_id"] for r in res.rows} == {101, 102, 103}
        pbl_row = next(r for r in res.rows if r["market_id"] == 102)
        assert pbl_row["reason"] == "Port City 88ers beat Harbor Blues 3-2."

    @pytest.mark.parametrize(
        ("window_key", "win_start", "stale_hours", "fresh_hours"),
        [
            ("today", START_24H, 11, 2),
            ("this_week", START_7D, 11, 4),
            ("this_month", START_30D, 18, 10),
        ],
    )
    def test_window_freshness_rejects_stale_latest_reading_and_accepts_fresh(
        self, window_key: str, win_start: datetime, stale_hours: int, fresh_hours: int
    ) -> None:
        """Checker re-read 2: newest reading must be fresh for its window (3h/6h/12h); 19h->11h daily excluded."""
        diag: dict[str, Any] = {}
        markets = _diverse_baseline_markets(start_at=win_start)
        markets.append(
            {
                "id": 9501,
                "name": "Stale Reading Harbor",
                "category": "politics",
                "league": "Civic",
                "status": "open",
                "settled_at": None,
                "created_at": LONG_LISTED,
                "resolution_date": FUTURE_CLOSE,
                "outcome_name": "Yes",
                "observations": [
                    _obs(win_start + timedelta(hours=5) if window_key == "today" else win_start, 0.32),
                    _obs(NOW - timedelta(hours=stale_hours), 0.57),
                ],
            }
        )
        markets.append(
            {
                "id": 9502,
                "name": "Fresh Reading Bay",
                "category": "science",
                "league": "Marine",
                "status": "open",
                "settled_at": None,
                "created_at": LONG_LISTED,
                "resolution_date": FUTURE_CLOSE,
                "outcome_name": "Yes",
                "observations": [
                    _obs(win_start, 0.30),
                    _obs(NOW - timedelta(hours=fresh_hours), 0.62),
                ],
            }
        )

        res = bm.select_biggest_movers(markets, window_key=window_key, now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        kept = {r["market_id"] for r in res.rows}
        assert 9501 not in kept
        assert 9502 in kept
        assert diag["trap_counts"]["missing_recent_observation"] == 1

    def test_start_jump_that_holds_through_now_is_kept_not_stripped_as_spike(self) -> None:
        """Checker re-read 3: 35% -> 59% 15m after start holding through now is kept cleanly."""
        diag: dict[str, Any] = {}
        markets = _diverse_baseline_markets(start_at=START_24H)[:3]
        markets.append(
            {
                "id": 9601,
                "name": "Sustained Early Jump Harbor",
                "category": "economics",
                "league": "Macro",
                "status": "open",
                "settled_at": None,
                "created_at": LONG_LISTED,
                "resolution_date": FUTURE_CLOSE,
                "outcome_name": "Yes",
                "observations": [
                    _obs(START_24H - timedelta(hours=6), 0.35),
                    _obs(START_24H, 0.35),
                    _obs(START_24H + timedelta(minutes=15), 0.59),
                    _obs(NOW - timedelta(minutes=10), 0.59),
                ],
            }
        )

        res = bm.select_biggest_movers(markets, window_key="today", now=NOW, diagnostics=diag)
        assert isinstance(res, RoundupMembers)
        row = next(r for r in res.rows if r["market_id"] == 9601)
        assert row["start_percent"] == 35
        assert row["rendered_percent"] == 59
        assert row["delta_points"] == 24
        assert diag["trap_counts"]["transient_venue_correction"] == 0

    def test_rejected_event_id_excluded_from_team_matching_list_and_map(self) -> None:
        """Checker re-read 9878: malformed event IDs leave team-matching list as well as events_by_id."""
        markets = _diverse_baseline_markets(start_at=START_24H)[:3]
        markets[0]["team_id"] = 777

        bad_events_seq = [
            {
                "id": float("inf"),
                "home_team_id": 777,
                "home_team_name": "Alpha Beetles",
                "away_team_name": "Beta Owls",
                "home_score": 4,
                "away_score": 1,
                "status": "final",
                "completed_at": NOW - timedelta(hours=2),
            },
            {
                "id": float("nan"),
                "away_team_id": 777,
                "home_team_name": "Gamma Lynx",
                "away_team_name": "Delta Jays",
                "home_score": 0,
                "away_score": 2,
                "status": "final",
                "completed_at": NOW - timedelta(hours=2),
            },
            {
                "id": "not-an-id",
                "home_team_id": 777,
                "home_team_name": "Epsilon Foxes",
                "away_team_name": "Zeta Bears",
                "home_score": 5,
                "away_score": 3,
                "status": "completed",
                "completed_at": NOW - timedelta(hours=2),
            },
        ]
        bad_events_map = {
            float("inf"): dict(bad_events_seq[0]),
            "bad-key": {"home_team_id": 777, **{k: v for k, v in bad_events_seq[0].items() if k != "id"}},
            9002: dict(bad_events_seq[1]),
        }

        for linked_events in (bad_events_seq, bad_events_map):
            res = bm.select_biggest_movers(
                markets,
                window_key="today",
                now=NOW,
                linked_events=linked_events,
            )
            assert isinstance(res, RoundupMembers)
            target_row = next(r for r in res.rows if r["market_id"] == 101)
            assert "reason" not in target_row

        # Direct call to derive_mover_reason also ignores explicit rejected event IDs.
        assert (
            bm.derive_mover_reason(
                markets[0],
                window_start=START_24H,
                now=NOW,
                linked_events_by_id={},
                linked_events_list=bad_events_seq,
                related_markets_list=[],
            )
            is None
        )

        # Adding one valid event alongside malformed ones supplies only the valid event's reason.
        valid_ev = {
            "id": 9003,
            "home_team_id": 777,
            "home_team_name": "Harbor Seals",
            "away_team_name": "Meadow Hawks",
            "home_score": 6,
            "away_score": 2,
            "status": "final",
            "completed_at": NOW - timedelta(hours=2),
        }
        res_mixed = bm.select_biggest_movers(
            markets,
            window_key="today",
            now=NOW,
            linked_events=[*bad_events_seq, valid_ev],
        )
        assert isinstance(res_mixed, RoundupMembers)
        mixed_row = next(r for r in res_mixed.rows if r["market_id"] == 101)
        assert mixed_row["reason"] == "Harbor Seals beat Meadow Hawks 6-2."

"""Adversarial unit and route tests for signed-in 'Your calls moved & settled' recap."""

from __future__ import annotations

import contextlib
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import math
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.dependencies import auth as auth_deps
from app.main import app
from app.models.models import (
    FuturesMarket,
    FuturesOutcome,
    GuessRodeoCard,
    GuessUserAnswer,
    GuessUserGame,
    User,
)
from app.services.database import get_db
from app.utils.guess_calls_recap import (
    MAX_OPEN_QUOTE_AGE_S,
    MIN_SWING_PP,
    build_calls_recap,
)
from app.utils.guess_daily import today_pt


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_type, _compiler, **_kw):  # pragma: no cover - DDL shim
    return "JSON"


NOW = datetime(2024, 7, 15, 18, 0, 0, tzinfo=timezone.utc)


def _mk_answer(**overrides):
    base = {
        "id": 1,
        "game_kind": "daily",
        "day_pt": date(2024, 7, 14),
        "card_id": "d-1",
        "card_kind": "chance",
        "market_id": 100,
        "outcome_id": 1001,
        "topic": "Sports",
        "guess_value": 65,
        "answer_value": 40,
        "answered_at": NOW - timedelta(hours=20),
    }
    base.update(overrides)
    return base


def _mk_market(mid: int = 100, **overrides):
    base = {
        "id": mid,
        "source": "kalshi",
        "external_id": f"KX-SYNTH-{mid}",
        "name": f"Synthetic Question {mid}",
        "status": "open",
        "settled_at": None,
        "resolution_date": NOW + timedelta(days=5),
        "market_metadata": None,
    }
    base.update(overrides)
    return base


def _mk_outcome(oid: int = 1001, mid: int = 100, **overrides):
    base = {
        "id": oid,
        "market_id": mid,
        "name": "Yes",
        "current_probability": Decimal("0.580000"),
        "is_winner": False,  # Matches Postgres server_default='false' on open rows
        "resolution_source": None,
        "last_updated": NOW - timedelta(minutes=30),
    }
    base.update(overrides)
    return base


class TestBuildCallsRecapPure:
    def test_open_row_with_decimal_prob_and_default_false_is_winner_reports_moved(self):
        res = build_calls_recap(
            [_mk_answer()],
            {100: _mk_market(100)},
            {1001: _mk_outcome(1001, 100, current_probability=Decimal("0.580000"), is_winner=False)},
            now=NOW,
        )
        assert res["available"] is True
        assert res["moved_count"] == 1
        assert res["settled_count"] == 0
        assert res["withheld_count"] == 0
        assert len(res["items"]) == 1
        item = res["items"][0]
        assert item["status"] == "moved"
        assert item["then_pct"] == 40
        assert item["then_display"] == "40%"
        assert item["now_pct"] == 58
        assert item["now_display"] == "58%"
        assert item["delta_pp"] == 18
        assert item["verdict"] is None
        assert item["settled_winner"] is None
        assert item["you_picked_pct"] == 65
        assert item["href"] == "/futures/100"

    def test_open_near_certain_and_near_zero_keep_boundary_labels_never_settled(self):
        answers = [
            _mk_answer(id=1, market_id=101, outcome_id=1011, answer_value=80, guess_value=85),
            _mk_answer(id=2, market_id=102, outcome_id=1021, answer_value=20, guess_value=15),
        ]
        markets = {
            101: _mk_market(101, status="open", resolution_date=NOW - timedelta(days=2)),
            102: _mk_market(102, status="open", resolution_date=NOW - timedelta(days=2)),
        }
        outcomes = {
            1011: _mk_outcome(1011, 101, current_probability=Decimal("0.997000"), is_winner=False),
            1021: _mk_outcome(1021, 102, current_probability=Decimal("0.002000"), is_winner=None),
        }
        res = build_calls_recap(answers, markets, outcomes, now=NOW)
        assert res["settled_count"] == 0
        assert res["moved_count"] == 2
        by_mid = {item["market_id"]: item for item in res["items"]}
        assert by_mid[101]["status"] == "moved"
        assert by_mid[101]["now_display"] == ">99%"
        assert by_mid[101]["verdict"] is None
        assert by_mid[102]["status"] == "moved"
        assert by_mid[102]["now_display"] == "<1%"
        assert by_mid[102]["verdict"] is None

    def test_settled_verdicts_across_chance_side_four_and_midpoint(self):
        answers = [
            _mk_answer(id=1, market_id=201, outcome_id=2011, card_kind="chance", guess_value=72, answer_value=45),
            _mk_answer(id=2, market_id=202, outcome_id=2021, card_kind="chance", guess_value=72, answer_value=60),
            _mk_answer(id=3, market_id=203, outcome_id=2031, card_kind="chance", guess_value=50, answer_value=40),
            _mk_answer(id=4, market_id=204, outcome_id=2041, card_kind="side", guess_value=1, answer_value=35),
            _mk_answer(id=5, market_id=205, outcome_id=2051, card_kind="side", guess_value=0, answer_value=55),
            _mk_answer(id=6, market_id=206, outcome_id=2061, card_kind="four", guess_value=1, answer_value=25),
        ]
        markets = {
            mid: _mk_market(mid, status="resolved", settled_at=NOW - timedelta(hours=3))
            for mid in range(201, 207)
        }
        outcomes = {
            2011: _mk_outcome(2011, 201, is_winner=True, resolution_source="api_settlement", current_probability=Decimal("1.000000")),
            2021: _mk_outcome(2021, 202, is_winner=False, resolution_source="api_settlement", current_probability=Decimal("0.000000")),
            2031: _mk_outcome(2031, 203, is_winner=True, resolution_source="clob_authoritative", current_probability=Decimal("1.000000")),
            2041: _mk_outcome(2041, 204, is_winner=True, resolution_source="api_settlement", current_probability=Decimal("1.000000")),
            2051: _mk_outcome(2051, 205, is_winner=True, resolution_source="api_settlement", current_probability=Decimal("1.000000")),
            2061: _mk_outcome(2061, 206, is_winner=False, resolution_source="clob_authoritative", current_probability=Decimal("0.000000")),
        }
        res = build_calls_recap(answers, markets, outcomes, now=NOW, limit=6)
        by_mid = {item["market_id"]: item for item in res["items"]}
        assert by_mid[201]["verdict"] == "nailed"
        assert by_mid[201]["now_display"] == "100%"
        assert by_mid[202]["verdict"] == "plot_twist"
        assert by_mid[202]["now_display"] == "0%"
        assert by_mid[203]["verdict"] is None
        assert by_mid[204]["verdict"] == "nailed"
        assert by_mid[204]["you_picked_side"] == "above_50"
        assert by_mid[205]["verdict"] == "plot_twist"
        assert by_mid[205]["you_picked_side"] == "below_50"
        assert by_mid[206]["verdict"] is None
        assert by_mid[206]["you_picked_pct"] is None
        assert by_mid[206]["you_picked_side"] is None

    def test_open_with_unverified_true_winner_without_source_is_withheld(self):
        res = build_calls_recap(
            [_mk_answer(market_id=300, outcome_id=3001)],
            {300: _mk_market(300, status="open", settled_at=None)},
            {3001: _mk_outcome(3001, 300, is_winner=True, resolution_source=None)},
            now=NOW,
        )
        assert res["items"] == []
        assert res["withheld_count"] == 1

    def test_open_with_verified_true_winner_and_source_is_settled(self):
        res = build_calls_recap(
            [_mk_answer(market_id=301, outcome_id=3011, guess_value=70, answer_value=45)],
            {301: _mk_market(301, status="open", settled_at=None)},
            {
                3011: _mk_outcome(
                    3011,
                    301,
                    is_winner=True,
                    resolution_source="api_settlement",
                    current_probability=Decimal("1.000000"),
                )
            },
            now=NOW,
        )
        assert res["settled_count"] == 1
        assert res["items"][0]["status"] == "settled"
        assert res["items"][0]["verdict"] == "nailed"

    @pytest.mark.parametrize(
        "market_override,outcome_override,label",
        [
            # Voided Kalshi market with default is_winner=False and no authoritative outcome
            (
                {"source": "kalshi", "status": "resolved", "market_metadata": {"venue_voided": True}},
                {"is_winner": False, "resolution_source": None, "current_probability": Decimal("0.470000")},
                "kalshi_void_no_source_nonterminal",
            ),
            # Voided Kalshi market with 0.00 and default is_winner=False
            (
                {"source": "kalshi", "status": "resolved", "market_metadata": {"venue_voided": True}},
                {"is_winner": False, "resolution_source": "pass2_guess", "current_probability": Decimal("0.000000")},
                "kalshi_void_guess_source_zero",
            ),
            # Voided stepped-payout Kalshi series (unknown on detail page)
            (
                {
                    "source": "kalshi",
                    "external_id": "KXLADDER-24JUL15",
                    "status": "resolved",
                    "market_metadata": {"venue_voided": True},
                },
                {"is_winner": False, "resolution_source": None, "current_probability": Decimal("0.500000")},
                "kalshi_ladder_void_unknown",
            ),
            # Retracted ungradeable_result on resolved market (both 0.0 and 0.995)
            (
                {"source": "kalshi", "status": "resolved"},
                {"is_winner": False, "resolution_source": "ungradeable_result", "current_probability": Decimal("0.000000")},
                "retracted_zero",
            ),
            (
                {"source": "polymarket", "status": "resolved"},
                {"is_winner": False, "resolution_source": "ungradeable_result", "current_probability": Decimal("0.995000")},
                "retracted_high_price",
            ),
            # Nonterminal price with no resolution_source
            (
                {"source": "polymarket", "status": "resolved"},
                {"is_winner": False, "resolution_source": None, "current_probability": Decimal("0.500000")},
                "polymarket_nonterminal_no_source",
            ),
            (
                {"source": "kalshi", "status": "resolved"},
                {"is_winner": False, "resolution_source": None, "current_probability": Decimal("0.500000")},
                "kalshi_nonterminal_no_source",
            ),
            # Nonterminal price even with authoritative source (detail contract unknown)
            (
                {"source": "polymarket", "status": "resolved"},
                {"is_winner": False, "resolution_source": "clob_authoritative", "current_probability": Decimal("0.500000")},
                "polymarket_nonterminal_authoritative",
            ),
            (
                {"source": "kalshi", "status": "resolved"},
                {"is_winner": False, "resolution_source": "api_settlement", "current_probability": Decimal("0.999000")},
                "kalshi_near_terminal_0999",
            ),
            (
                {"source": "polymarket", "status": "resolved"},
                {"is_winner": False, "resolution_source": "clob_authoritative", "current_probability": Decimal("0.001000")},
                "polymarket_near_terminal_0001",
            ),
            # Ineligible sources: guess-family, price-derived, withdrawals
            (
                {"source": "kalshi", "status": "resolved"},
                {"is_winner": False, "resolution_source": "pass2_guess", "current_probability": Decimal("0.000000")},
                "guess_family",
            ),
            (
                {"source": "kalshi", "status": "resolved"},
                {"is_winner": False, "resolution_source": "clean_resolution", "current_probability": Decimal("0.000000")},
                "clean_resolution",
            ),
            (
                {"source": "kalshi", "status": "resolved"},
                {"is_winner": False, "resolution_source": "settlement_sync", "current_probability": Decimal("0.000000")},
                "settlement_sync",
            ),
            (
                {"source": "kalshi", "status": "resolved"},
                {"is_winner": False, "resolution_source": "did_not_play", "current_probability": Decimal("0.000000")},
                "did_not_play",
            ),
            (
                {"source": "kalshi", "status": "resolved"},
                {"is_winner": False, "resolution_source": "withdrew", "current_probability": Decimal("0.000000")},
                "withdrew",
            ),
            # Missing stored price or conflicting price vs is_winner
            (
                {"source": "kalshi", "status": "resolved"},
                {"is_winner": False, "resolution_source": "api_settlement", "current_probability": None},
                "missing_price_resolved",
            ),
            (
                {"source": "polymarket", "status": "resolved"},
                {"is_winner": False, "resolution_source": "clob_authoritative", "current_probability": Decimal("1.000000")},
                "conflict_false_at_one",
            ),
            (
                {"source": "polymarket", "status": "resolved"},
                {"is_winner": True, "resolution_source": "clob_authoritative", "current_probability": Decimal("0.000000")},
                "conflict_true_at_zero",
            ),
        ],
    )
    def test_resolved_void_ungradeable_and_unknown_markets_are_withheld(
        self, market_override, outcome_override, label
    ):
        mkt = _mk_market(350, settled_at=NOW - timedelta(hours=2), **market_override)
        out = _mk_outcome(3501, 350, **outcome_override)
        res = build_calls_recap(
            [_mk_answer(market_id=350, outcome_id=3501, answer_value=45, guess_value=70)],
            {350: mkt},
            {3501: out},
            now=NOW,
        )
        assert res["items"] == [], label
        assert res["settled_count"] == 0, label
        assert res["withheld_count"] == 1, label

    @pytest.mark.parametrize(
        "source,resolution_source,is_winner,prob,expected_pct,expected_display,expected_verdict",
        [
            ("kalshi", "api_settlement", False, Decimal("0.000000"), 0, "0%", "plot_twist"),
            ("kalshi", "api_settlement", True, Decimal("1.000000"), 100, "100%", "nailed"),
            ("polymarket", "clob_authoritative", False, Decimal("0.000000"), 0, "0%", "plot_twist"),
            ("polymarket", "clob_authoritative", True, Decimal("1.000000"), 100, "100%", "nailed"),
        ],
    )
    def test_authoritative_terminal_zero_and_hundred_controls_still_settle(
        self, source, resolution_source, is_winner, prob, expected_pct, expected_display, expected_verdict
    ):
        mkt = _mk_market(360, source=source, status="resolved", settled_at=NOW - timedelta(hours=1))
        out = _mk_outcome(3601, 360, is_winner=is_winner, resolution_source=resolution_source, current_probability=prob)
        res = build_calls_recap(
            [_mk_answer(market_id=360, outcome_id=3601, answer_value=45, guess_value=70)],
            {360: mkt},
            {3601: out},
            now=NOW,
        )
        assert res["settled_count"] == 1
        item = res["items"][0]
        assert item["status"] == "settled"
        assert item["now_pct"] == expected_pct
        assert item["now_display"] == expected_display
        assert item["verdict"] == expected_verdict

    def test_reversed_answer_order_produces_byte_identical_output(self):
        answers = [
            _mk_answer(id=1, market_id=10, outcome_id=101, answer_value=40, answered_at=NOW - timedelta(hours=30)),
            _mk_answer(id=2, market_id=10, outcome_id=101, answer_value=50, answered_at=NOW - timedelta(hours=10)),
            _mk_answer(id=3, market_id=20, outcome_id=201, answer_value=30, answered_at=NOW - timedelta(hours=12)),
            _mk_answer(id=4, market_id=30, outcome_id=301, answer_value=25, answered_at=NOW - timedelta(hours=8)),
        ]
        markets = {
            10: _mk_market(10),
            20: _mk_market(20, status="resolved", settled_at=NOW - timedelta(hours=2)),
            30: _mk_market(30),
        }
        outcomes = {
            101: _mk_outcome(101, 10, current_probability=Decimal("0.680000")),
            201: _mk_outcome(201, 20, is_winner=True, resolution_source="api_settlement", current_probability=Decimal("1.000000")),
            301: _mk_outcome(301, 30, current_probability=Decimal("0.600000")),
        }
        forward = build_calls_recap(answers, markets, outcomes, now=NOW, limit=6)
        backward = build_calls_recap(list(reversed(answers)), markets, outcomes, now=NOW, limit=6)
        assert forward == backward
        # Deduplication keeps latest answer for market 10 (then_pct=50, delta=+18).
        by_mid = {item["market_id"]: item for item in forward["items"]}
        assert by_mid[10]["then_pct"] == 50
        assert by_mid[10]["delta_pp"] == 18
        # Settled comes before moved.
        assert forward["items"][0]["market_id"] == 20

    def test_mixed_naive_and_aware_timestamps_and_lookback_cutoff(self):
        naive_recent = datetime(2024, 7, 14, 18, 0, 0)  # Treated as UTC
        pt_recent = datetime(2024, 7, 14, 11, 0, 0, tzinfo=timezone(timedelta(hours=-7)))  # Same instant
        iso_recent = "2024-07-14T18:00:00Z"
        too_old = NOW - timedelta(days=15)
        answers = [
            _mk_answer(id=1, market_id=401, outcome_id=4011, answered_at=naive_recent),
            _mk_answer(id=2, market_id=402, outcome_id=4021, answered_at=pt_recent),
            _mk_answer(id=3, market_id=403, outcome_id=4031, answered_at=iso_recent),
            _mk_answer(id=4, market_id=404, outcome_id=4041, answered_at=too_old),
        ]
        markets = {mid: _mk_market(mid) for mid in (401, 402, 403, 404)}
        outcomes = {
            4011: _mk_outcome(4011, 401, current_probability=Decimal("0.600000")),
            4021: _mk_outcome(4021, 402, current_probability=Decimal("0.600000")),
            4031: _mk_outcome(4031, 403, current_probability=Decimal("0.600000")),
            4041: _mk_outcome(4041, 404, current_probability=Decimal("0.900000")),
        }
        res = build_calls_recap(answers, markets, outcomes, now=NOW, lookback_days=14)
        assert res["checked_count"] == 3
        assert len({item["answered_at"] for item in res["items"]}) == 1
        assert {item["market_id"] for item in res["items"]} == {401, 402, 403}

    def test_legacy_srv_bank_card_resolution_prevents_16675_collision(self):
        answers = [
            # Resolved by bank_targets: srv-4501 -> real market 9001 (NOT 4501).
            _mk_answer(id=1, card_id="srv-4501", market_id=4501, outcome_id=None, answer_value=30),
            # Unresolved srv-4502 with market_id == card number -> MUST be withheld.
            _mk_answer(id=2, card_id="srv-4502", market_id=4502, outcome_id=None, answer_value=30),
        ]
        markets = {
            4501: _mk_market(4501, name="Wrong Colliding Market"),
            4502: _mk_market(4502, name="Another Wrong Market"),
            9001: _mk_market(9001, name="Real Mapped Market"),
        }
        outcomes = {
            45011: _mk_outcome(45011, 4501, name="Yes", current_probability=Decimal("0.900000")),
            45012: _mk_outcome(45012, 4501, name="No", current_probability=Decimal("0.100000")),
            45021: _mk_outcome(45021, 4502, name="Yes", current_probability=Decimal("0.900000")),
            45022: _mk_outcome(45022, 4502, name="No", current_probability=Decimal("0.100000")),
            90011: _mk_outcome(90011, 9001, name="Yes", current_probability=Decimal("0.620000")),
        }
        res = build_calls_recap(
            answers, markets, outcomes, {4501: (9001, 90011)}, now=NOW
        )
        assert len(res["items"]) == 1
        assert res["items"][0]["market_id"] == 9001
        assert res["items"][0]["title"] == "Real Mapped Market"
        assert res["withheld_count"] == 1

    @pytest.mark.parametrize(
        "market_override,outcome_override,answer_override",
        [
            # Stale quote (>24h)
            ({}, {"last_updated": NOW - timedelta(seconds=MAX_OPEN_QUOTE_AGE_S + 1)}, {}),
            # Missing last_updated
            ({}, {"last_updated": None}, {}),
            # Future last_updated
            ({}, {"last_updated": NOW + timedelta(minutes=5)}, {}),
            # NaN / Inf / out-of-range probs
            ({}, {"current_probability": float("nan")}, {}),
            ({}, {"current_probability": float("inf")}, {}),
            ({}, {"current_probability": Decimal("NaN")}, {}),
            ({}, {"current_probability": Decimal("0.000000")}, {}),
            ({}, {"current_probability": Decimal("1.000000")}, {}),
            ({}, {"current_probability": True}, {}),
            # Swing below minimum threshold
            ({}, {"current_probability": Decimal(str((40 + MIN_SWING_PP - 1) / 100))}, {"answer_value": 40}),
            # Cancelled / voided / refunded / suspended even with stale boolean is_winner
            ({"status": "cancelled"}, {"is_winner": True, "resolution_source": "api_settlement", "current_probability": Decimal("1.000000")}, {}),
            ({"status": "voided"}, {"is_winner": False, "resolution_source": "api_settlement", "current_probability": Decimal("0.000000")}, {}),
            ({"status": "refunded"}, {"is_winner": False}, {}),
            ({"status": "suspended"}, {"current_probability": Decimal("0.850000")}, {}),
            # Closed without settled_at or is_winner=True
            ({"status": "closed", "settled_at": None}, {"is_winner": False}, {}),
            # Resolved with non-boolean is_winner
            ({"status": "resolved", "settled_at": NOW}, {"is_winner": None}, {}),
            # Mismatched outcome.market_id
            ({}, {"market_id": 999}, {}),
            # Unsupported multi-market card kinds
            ({}, {}, {"card_kind": "versus"}),
            ({}, {}, {"card_kind": "leader"}),
            ({}, {}, {"card_kind": "duo"}),
            ({}, {}, {"card_kind": "count"}),
            # Blank title
            ({"name": "   "}, {}, {}),
            # Invalid side guess_value
            ({}, {}, {"card_kind": "side", "guess_value": 50}),
        ],
    )
    def test_withholds_unverified_ambiguous_stale_or_invalid_inputs(
        self, market_override, outcome_override, answer_override
    ):
        ans = _mk_answer(**answer_override)
        mkt = _mk_market(100, **market_override)
        out = _mk_outcome(1001, 100, **outcome_override)
        res = build_calls_recap([ans], {100: mkt}, {1001: out}, now=NOW)
        assert res["items"] == []
        assert res["withheld_count"] == 1

    def test_ambiguous_multi_outcome_without_outcome_id_is_withheld(self):
        ans = _mk_answer(market_id=500, outcome_id=None)
        mkt = _mk_market(500)
        outcomes = {
            5001: _mk_outcome(5001, 500, name="Option A", current_probability=Decimal("0.60")),
            5002: _mk_outcome(5002, 500, name="Option B", current_probability=Decimal("0.25")),
            5003: _mk_outcome(5003, 500, name="Option C", current_probability=Decimal("0.15")),
        }
        res = build_calls_recap([ans], {500: mkt}, outcomes, now=NOW)
        assert res["items"] == []
        assert res["withheld_count"] == 1

    def test_binary_yes_no_without_outcome_id_resolves_yes_outcome(self):
        ans = _mk_answer(market_id=501, outcome_id=None, answer_value=35)
        mkt = _mk_market(501)
        outcomes = {
            5011: _mk_outcome(5011, 501, name="No", current_probability=Decimal("0.42")),
            5012: _mk_outcome(5012, 501, name="Yes", current_probability=Decimal("0.58")),
        }
        res = build_calls_recap([ans], {501: mkt}, outcomes, now=NOW)
        assert len(res["items"]) == 1
        assert res["items"][0]["outcome_id"] == 5012
        assert res["items"][0]["now_pct"] == 58

    @pytest.mark.parametrize("reverse_outcomes", [False, True])
    @pytest.mark.parametrize("inferred_outcome", [False, True])
    @pytest.mark.parametrize("age_minutes", [15, 360])
    def test_ruling_418a_zero_bid_open_kalshi_withheld_and_positive_bid_kept(
        self, reverse_outcomes, inferred_outcome, age_minutes
    ):
        updated = NOW - timedelta(minutes=age_minutes)
        ans = _mk_answer(
            id=1,
            market_id=610,
            outcome_id=None if inferred_outcome else 6101,
            answer_value=40,
            guess_value=45,
        )
        mkt = _mk_market(610, source="kalshi", status="open", mutually_exclusive=True)
        pair = [
            _mk_outcome(
                6101,
                610,
                name="Yes",
                current_probability=Decimal("0.010000"),
                current_yes_bid=Decimal("0.0000"),
                current_yes_ask=Decimal("0.0100"),
                last_updated=updated,
            ),
            _mk_outcome(
                6102,
                610,
                name="No",
                current_probability=Decimal("0.990000"),
                current_yes_bid=Decimal("0.9900"),
                current_yes_ask=Decimal("1.0000"),
                last_updated=updated,
            ),
        ]
        if reverse_outcomes:
            pair.reverse()
        outcomes = {o["id"]: o for o in pair}
        withheld_res = build_calls_recap([ans], {610: mkt}, outcomes, now=NOW)
        assert withheld_res["items"] == []
        assert withheld_res["withheld_count"] == 1
        assert withheld_res["moved_count"] == 0

        # Positive-bid control: bid=0.01, ask=0.03, prob=0.02 -> shown at 2% (-38 pts).
        control_pair = [
            _mk_outcome(
                6101,
                610,
                name="Yes",
                current_probability=Decimal("0.020000"),
                current_yes_bid=Decimal("0.0100"),
                current_yes_ask=Decimal("0.0300"),
                last_updated=updated,
            ),
            _mk_outcome(
                6102,
                610,
                name="No",
                current_probability=Decimal("0.980000"),
                current_yes_bid=Decimal("0.9700"),
                current_yes_ask=Decimal("0.9900"),
                last_updated=updated,
            ),
        ]
        if reverse_outcomes:
            control_pair.reverse()
        control_outcomes = {o["id"]: o for o in control_pair}
        kept_res = build_calls_recap([ans], {610: mkt}, control_outcomes, now=NOW)
        assert len(kept_res["items"]) == 1
        item = kept_res["items"][0]
        assert item["outcome_id"] == 6101
        assert item["now_pct"] == 2
        assert item["now_display"] == "2%"
        assert item["delta_pp"] == -38

    @pytest.mark.parametrize("source", ["kalshi", "polymarket"])
    @pytest.mark.parametrize("reverse_outcomes", [False, True])
    @pytest.mark.parametrize("inferred_outcome", [False, True])
    def test_whole_field_percent_allocation_parity_before_5pt_cutoff(
        self, source, reverse_outcomes, inferred_outcome
    ):
        mkt = _mk_market(620, source=source, status="open", mutually_exclusive=True)
        pair = [
            _mk_outcome(
                6201,
                620,
                name="Yes",
                current_probability=Decimal("0.435000"),
                current_yes_bid=Decimal("0.4300") if source == "kalshi" else None,
                current_yes_ask=Decimal("0.4400") if source == "kalshi" else None,
                last_updated=NOW - timedelta(minutes=20),
            ),
            _mk_outcome(
                6202,
                620,
                name="No",
                current_probability=Decimal("0.565000"),
                current_yes_bid=Decimal("0.5600") if source == "kalshi" else None,
                current_yes_ask=Decimal("0.5700") if source == "kalshi" else None,
                last_updated=NOW - timedelta(minutes=20),
            ),
        ]
        if reverse_outcomes:
            pair.reverse()
        outcomes = {o["id"]: o for o in pair}

        # Starting at 39%: whole-field Yes is 43% (+4 pts < 5) -> withheld.
        ans_39 = _mk_answer(
            id=1,
            market_id=620,
            outcome_id=None if inferred_outcome else 6201,
            answer_value=39,
            guess_value=50,
        )
        res_39 = build_calls_recap([ans_39], {620: mkt}, outcomes, now=NOW)
        assert res_39["items"] == []
        assert res_39["withheld_count"] == 1
        assert res_39["moved_count"] == 0

        # Starting at 30%: whole-field Yes is 43% (+13 pts, not +14 pts) -> included.
        ans_30 = _mk_answer(
            id=2,
            market_id=620,
            outcome_id=None if inferred_outcome else 6201,
            answer_value=30,
            guess_value=50,
        )
        res_30 = build_calls_recap([ans_30], {620: mkt}, outcomes, now=NOW)
        assert len(res_30["items"]) == 1
        item = res_30["items"][0]
        assert item["outcome_id"] == 6201
        assert item["now_pct"] == 43
        assert item["now_display"] == "43%"
        assert item["delta_pp"] == 13

    @pytest.mark.parametrize(
        "label,yes_prob,yes_bid,yes_ask,no_prob,no_bid,no_ask,expected_withheld,expected_pct,expected_delta",
        [
            # Wide empty-book midpoint (withheld) and tight control (allowed)
            ("empty_book_50_1_99", "0.500000", "0.0100", "0.9900", "0.500000", "0.0100", "0.9900", True, None, None),
            ("tight_book_50_49_51", "0.500000", "0.4900", "0.5100", "0.500000", "0.4900", "0.5100", False, 50, 10),
            # Book-contradicted high stored probability (withheld) and aligned control (allowed)
            ("refuted_65_39_41", "0.650000", "0.3900", "0.4100", "0.350000", "0.5900", "0.6100", True, None, None),
            ("aligned_65_64_66", "0.650000", "0.6400", "0.6600", "0.350000", "0.3400", "0.3600", False, 65, 25),
            # Book-contradicted low stored probability (withheld) and aligned control (allowed)
            ("refuted_15_39_41", "0.150000", "0.3900", "0.4100", "0.850000", "0.5900", "0.6100", True, None, None),
            ("aligned_15_14_16", "0.150000", "0.1400", "0.1600", "0.850000", "0.8400", "0.8600", False, 15, -25),
        ],
    )
    @pytest.mark.parametrize("reverse_outcomes", [False, True])
    @pytest.mark.parametrize("inferred_outcome", [False, True])
    @pytest.mark.parametrize("age_minutes", [15, 360])
    def test_full_per_leg_price_screen_24_withheld_and_24_controls(
        self,
        label,
        yes_prob,
        yes_bid,
        yes_ask,
        no_prob,
        no_bid,
        no_ask,
        expected_withheld,
        expected_pct,
        expected_delta,
        reverse_outcomes,
        inferred_outcome,
        age_minutes,
    ):
        updated = NOW - timedelta(minutes=age_minutes)
        ans = _mk_answer(
            id=1,
            market_id=630,
            outcome_id=None if inferred_outcome else 6301,
            answer_value=40,
            guess_value=45,
        )
        mkt = _mk_market(630, source="kalshi", status="open", mutually_exclusive=True)
        pair = [
            _mk_outcome(
                6301,
                630,
                name="Yes",
                current_probability=Decimal(yes_prob),
                current_yes_bid=Decimal(yes_bid),
                current_yes_ask=Decimal(yes_ask),
                volume=None,
                price_changed_at=None,
                last_updated=updated,
            ),
            _mk_outcome(
                6302,
                630,
                name="No",
                current_probability=Decimal(no_prob),
                current_yes_bid=Decimal(no_bid),
                current_yes_ask=Decimal(no_ask),
                volume=None,
                price_changed_at=None,
                last_updated=updated,
            ),
        ]
        if reverse_outcomes:
            pair.reverse()
        outcomes = {o["id"]: o for o in pair}
        res = build_calls_recap([ans], {630: mkt}, outcomes, now=NOW)
        if expected_withheld:
            assert res["items"] == [], label
            assert res["withheld_count"] == 1, label
            assert res["moved_count"] == 0, label
        else:
            assert len(res["items"]) == 1, label
            item = res["items"][0]
            assert item["outcome_id"] == 6301, label
            assert item["now_pct"] == expected_pct, label
            assert item["now_display"] == f"{expected_pct}%", label
            assert item["delta_pp"] == expected_delta, label


class _SyncAsyncSession:
    def __init__(self, session):
        self._session = session

    async def scalars(self, statement):
        return self._session.scalars(statement)

    async def execute(self, statement, params=None):
        return self._session.execute(statement, params or {})


def _setup_recap_db():
    engine = create_engine("sqlite:///:memory:")
    pending = [
        User.__table__,
        GuessUserGame.__table__,
        GuessUserAnswer.__table__,
        GuessRodeoCard.__table__,
        FuturesMarket.__table__,
        FuturesOutcome.__table__,
    ]
    seen = {}
    while pending:
        table = pending.pop()
        if table.key in seen:
            continue
        seen[table.key] = table
        for fk in table.foreign_keys:
            if fk.column.table.key not in seen:
                pending.append(fk.column.table)
    for table in seen.values():
        table.create(engine, checkfirst=True)
    return sessionmaker(bind=engine)()


def _seed_user(session, user_id: int, username: str):
    session.add(
        User(
            id=user_id,
            firebase_uid=f"uid-{username}",
            email=f"{username}@example.test",
            access_level="user",
        )
    )
    session.commit()


def _seed_game_answer(session, *, user_id: int, game_id: int, card_id: str, market_id: int | None, outcome_id: int | None, day: date, answer_value: int, guess_value: int):
    session.add(
        GuessUserGame(
            id=game_id,
            user_id=user_id,
            game_kind="daily",
            day_pt=day,
            client_game_id=f"cid-{game_id}",
            score=100,
            correct_count=1,
            cards_count=1,
        )
    )
    session.flush()
    session.add(
        GuessUserAnswer(
            game_id=game_id,
            user_id=user_id,
            game_kind="daily",
            day_pt=day,
            card_index=0,
            card_id=card_id,
            card_kind="chance",
            market_id=market_id,
            outcome_id=outcome_id,
            topic="Sports",
            guess_value=guess_value,
            answer_value=answer_value,
            answered_at=datetime.now(timezone.utc) - timedelta(hours=12),
        )
    )
    session.commit()


@pytest.mark.asyncio
async def test_calls_recap_route_requires_auth():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/guess/me/calls-recap")
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_calls_recap_route_scopes_to_current_user_and_resolves_bank_card():
    session = _setup_recap_db()
    _seed_user(session, 1, "alpha_player")
    _seed_user(session, 2, "beta_player")
    recent_day = today_pt() - timedelta(days=1)

    now_utc = datetime.now(timezone.utc)
    # Market 7001 is player 1's real bank-mapped target.
    session.add(FuturesMarket(id=7001, source="kalshi", external_id="KX-7001", name="Alpha Mapped Call", status="open"))
    session.add(
        FuturesOutcome(
            id=70011,
            market_id=7001,
            external_id="KX-7001-Y",
            name="Yes",
            current_probability=Decimal("0.640000"),
            is_winner=False,
            last_updated=now_utc - timedelta(minutes=15),
        )
    )
    # Market 8801 collides with srv-8801 card number (must NOT be returned).
    session.add(FuturesMarket(id=8801, source="kalshi", external_id="KX-8801", name="Wrong Collision", status="open"))
    session.add(
        FuturesOutcome(
            id=88011,
            market_id=8801,
            external_id="KX-8801-Y",
            name="Yes",
            current_probability=Decimal("0.950000"),
            is_winner=False,
            last_updated=now_utc - timedelta(minutes=15),
        )
    )
    # Market 7002 belongs to player 2 ONLY (must NEVER leak to player 1).
    session.add(FuturesMarket(id=7002, source="kalshi", external_id="KX-7002", name="Beta Secret Call", status="resolved", settled_at=now_utc - timedelta(hours=1)))
    session.add(
        FuturesOutcome(
            id=70021,
            market_id=7002,
            external_id="KX-7002-Y",
            name="Yes",
            current_probability=Decimal("1.000000"),
            is_winner=True,
            resolution_source="api_settlement",
            last_updated=now_utc - timedelta(hours=1),
        )
    )
    session.add(
        GuessRodeoCard(
            id=8801,
            card_kind="single_outcome",
            card_key="synthetic-bank-card-8801",
            prompt="Synthetic bank card",
            topic="Sports",
            formula={},
            tags={},
            sub="",
            market_id=7001,
            outcome_id=70011,
            active=True,
            version=1,
        )
    )
    session.commit()

    _seed_game_answer(
        session,
        user_id=1,
        game_id=10,
        card_id="srv-8801",
        market_id=8801,
        outcome_id=None,
        day=recent_day,
        answer_value=40,
        guess_value=62,
    )
    _seed_game_answer(
        session,
        user_id=2,
        game_id=20,
        card_id="d-beta",
        market_id=7002,
        outcome_id=70021,
        day=recent_day,
        answer_value=30,
        guess_value=75,
    )

    fake_user = SimpleNamespace(id=1)

    async def _override_db():
        yield _SyncAsyncSession(session)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[auth_deps.get_current_user] = lambda: fake_user
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/guess/me/calls-recap")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert len(body["items"]) == 1
    assert body["items"][0]["market_id"] == 7001
    assert body["items"][0]["title"] == "Alpha Mapped Call"
    assert body["items"][0]["now_display"] == "64%"
    assert body["items"][0]["delta_pp"] == 24
    assert "Beta Secret Call" not in str(body)
    assert "Wrong Collision" not in str(body)


@pytest.mark.asyncio
async def test_calls_recap_route_returns_available_false_when_table_missing():
    class _MissingTableSession:
        async def scalars(self, _stmt):
            raise OperationalError(
                "SELECT * FROM guess_user_answers",
                {},
                Exception('relation "guess_user_answers" does not exist'),
            )

    async def _override_db():
        yield _MissingTableSession()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[auth_deps.get_current_user] = lambda: SimpleNamespace(id=1)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/guess/me/calls-recap")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is False
    assert body["items"] == []


@pytest.mark.asyncio
async def test_calls_recap_route_enforces_418a_and_whole_field_percent_parity():
    session = _setup_recap_db()
    _seed_user(session, 1, "parity_player")
    recent_day = today_pt() - timedelta(days=1)
    now_utc = datetime.now(timezone.utc)

    # Market 7101: open Kalshi zero-bid Yes=0.01, bid=0, ask=0.01 -> withheld under 418-A.
    session.add(FuturesMarket(id=7101, source="kalshi", external_id="KX-7101", name="Zero Bid Call", status="open", mutually_exclusive=True))
    session.add_all([
        FuturesOutcome(id=71011, market_id=7101, external_id="KX-7101-Y", name="Yes", current_probability=Decimal("0.010000"), current_yes_bid=Decimal("0.0000"), current_yes_ask=Decimal("0.0100"), is_winner=False, last_updated=now_utc - timedelta(minutes=10)),
        FuturesOutcome(id=71012, market_id=7101, external_id="KX-7101-N", name="No", current_probability=Decimal("0.990000"), current_yes_bid=Decimal("0.9900"), current_yes_ask=Decimal("1.0000"), is_winner=False, last_updated=now_utc - timedelta(minutes=10)),
    ])
    # Market 7102: positive-bid control Yes=0.02, bid=0.01, ask=0.03 -> kept at 2% (-38 pts).
    session.add(FuturesMarket(id=7102, source="kalshi", external_id="KX-7102", name="Positive Bid Control", status="open", mutually_exclusive=True))
    session.add_all([
        FuturesOutcome(id=71021, market_id=7102, external_id="KX-7102-Y", name="Yes", current_probability=Decimal("0.020000"), current_yes_bid=Decimal("0.0100"), current_yes_ask=Decimal("0.0300"), is_winner=False, last_updated=now_utc - timedelta(minutes=10)),
        FuturesOutcome(id=71022, market_id=7102, external_id="KX-7102-N", name="No", current_probability=Decimal("0.980000"), current_yes_bid=Decimal("0.9700"), current_yes_ask=Decimal("0.9900"), is_winner=False, last_updated=now_utc - timedelta(minutes=10)),
    ])
    # Market 7103: Yes 0.435 / No 0.565, started at 39% -> allocated 43% (+4 pts < 5) -> withheld.
    session.add(FuturesMarket(id=7103, source="polymarket", external_id="PM-7103", name="Whole Field Below Cutoff", status="open", mutually_exclusive=True))
    session.add_all([
        FuturesOutcome(id=71031, market_id=7103, external_id="PM-7103-Y", name="Yes", current_probability=Decimal("0.435000"), is_winner=False, last_updated=now_utc - timedelta(minutes=10)),
        FuturesOutcome(id=71032, market_id=7103, external_id="PM-7103-N", name="No", current_probability=Decimal("0.565000"), is_winner=False, last_updated=now_utc - timedelta(minutes=10)),
    ])
    # Market 7104: Yes 0.435 / No 0.565, started at 30% -> allocated 43% (+13 pts, not +14).
    session.add(FuturesMarket(id=7104, source="polymarket", external_id="PM-7104", name="Whole Field Control", status="open", mutually_exclusive=True))
    session.add_all([
        FuturesOutcome(id=71041, market_id=7104, external_id="PM-7104-Y", name="Yes", current_probability=Decimal("0.435000"), is_winner=False, last_updated=now_utc - timedelta(minutes=10)),
        FuturesOutcome(id=71042, market_id=7104, external_id="PM-7104-N", name="No", current_probability=Decimal("0.565000"), is_winner=False, last_updated=now_utc - timedelta(minutes=10)),
    ])
    session.commit()

    _seed_game_answer(session, user_id=1, game_id=101, card_id="d-1", market_id=7101, outcome_id=None, day=recent_day, answer_value=40, guess_value=45)
    _seed_game_answer(session, user_id=1, game_id=102, card_id="d-2", market_id=7102, outcome_id=None, day=recent_day - timedelta(days=1), answer_value=40, guess_value=45)
    _seed_game_answer(session, user_id=1, game_id=103, card_id="d-3", market_id=7103, outcome_id=None, day=recent_day - timedelta(days=2), answer_value=39, guess_value=50)
    _seed_game_answer(session, user_id=1, game_id=104, card_id="d-4", market_id=7104, outcome_id=None, day=recent_day - timedelta(days=3), answer_value=30, guess_value=50)

    async def _override_db():
        yield _SyncAsyncSession(session)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[auth_deps.get_current_user] = lambda: SimpleNamespace(id=1)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/guess/me/calls-recap?limit=6")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    body = resp.json()
    assert body["withheld_count"] == 2
    assert body["moved_count"] == 2
    by_mid = {item["market_id"]: item for item in body["items"]}
    assert set(by_mid) == {7102, 7104}
    assert by_mid[7102]["now_pct"] == 2
    assert by_mid[7102]["now_display"] == "2%"
    assert by_mid[7102]["delta_pp"] == -38
    assert by_mid[7104]["now_pct"] == 43
    assert by_mid[7104]["now_display"] == "43%"
    assert by_mid[7104]["delta_pp"] == 13


@pytest.mark.asyncio
async def test_calls_recap_route_withholds_empty_book_and_book_refuted_open_quotes():
    session = _setup_recap_db()
    _seed_user(session, 1, "screen_player")
    recent_day = today_pt() - timedelta(days=1)
    now_utc = datetime.now(timezone.utc)

    cases = [
        # (market_id, yes_p, yes_b, yes_a, no_p, no_b, no_a, day_offset)
        (7201, "0.500000", "0.0100", "0.9900", "0.500000", "0.0100", "0.9900", 0),  # empty book -> withheld
        (7202, "0.500000", "0.4900", "0.5100", "0.500000", "0.4900", "0.5100", 1),  # tight book -> +10 pts
        (7203, "0.650000", "0.3900", "0.4100", "0.350000", "0.5900", "0.6100", 2),  # refuted high -> withheld
        (7204, "0.650000", "0.6400", "0.6600", "0.350000", "0.3400", "0.3600", 3),  # aligned high -> +25 pts
        (7205, "0.150000", "0.3900", "0.4100", "0.850000", "0.5900", "0.6100", 4),  # refuted low -> withheld
        (7206, "0.150000", "0.1400", "0.1600", "0.850000", "0.8400", "0.8600", 5),  # aligned low -> -25 pts
    ]
    for idx, (mid, yp, yb, ya, np_, nb, na, off) in enumerate(cases, start=1):
        session.add(FuturesMarket(id=mid, source="kalshi", external_id=f"KX-{mid}", name=f"Screen Case {mid}", status="open", mutually_exclusive=True))
        session.add_all([
            FuturesOutcome(id=mid * 10 + 1, market_id=mid, external_id=f"KX-{mid}-Y", name="Yes", current_probability=Decimal(yp), current_yes_bid=Decimal(yb), current_yes_ask=Decimal(ya), is_winner=False, last_updated=now_utc - timedelta(minutes=15)),
            FuturesOutcome(id=mid * 10 + 2, market_id=mid, external_id=f"KX-{mid}-N", name="No", current_probability=Decimal(np_), current_yes_bid=Decimal(nb), current_yes_ask=Decimal(na), is_winner=False, last_updated=now_utc - timedelta(minutes=15)),
        ])
        _seed_game_answer(session, user_id=1, game_id=200 + idx, card_id=f"d-{mid}", market_id=mid, outcome_id=None, day=recent_day - timedelta(days=off), answer_value=40, guess_value=45)
    session.commit()

    async def _override_db():
        yield _SyncAsyncSession(session)

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[auth_deps.get_current_user] = lambda: SimpleNamespace(id=1)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/guess/me/calls-recap?limit=6")
    finally:
        app.dependency_overrides.clear()

    assert resp.status_code == 200
    body = resp.json()
    assert body["withheld_count"] == 3
    assert body["moved_count"] == 3
    by_mid = {item["market_id"]: item for item in body["items"]}
    assert set(by_mid) == {7202, 7204, 7206}
    assert by_mid[7202]["now_display"] == "50%" and by_mid[7202]["delta_pp"] == 10
    assert by_mid[7204]["now_display"] == "65%" and by_mid[7204]["delta_pp"] == 25
    assert by_mid[7206]["now_display"] == "15%" and by_mid[7206]["delta_pp"] == -25

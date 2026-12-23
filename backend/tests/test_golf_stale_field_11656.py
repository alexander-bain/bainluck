"""#11656 / Call 523 — reused DataGolf board must not leak prior-field rows.

When DataGolf moves a board across two consecutive tournaments (or drops a
withdrawn entrant), ``tasks/datagolf.py`` sets ``current_probability = None`` on
absent rows while leaving their stale ``opening_probability`` and
``calibration_probability`` intact. ``_assemble_completed_winner_field`` fell
back to those stale lines via ``_settled_outcome_signal`` and admitted the
absent rows into ``dg_field``, ranking them as high-priced also-rans on the
finished tournament page.

Distinct from:
- #11315 (resolved DataGolf market with 0 winners taking fresh pre-tournament
  writes after status lagged result), and
- #1625 (lexical matching admitting foreign-domain markets, prop outcomes, or
  graded winners outside the DataGolf field).

All names and tournaments here are invented; zero wall-clock dates are used.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from unittest.mock import AsyncMock

import pytest

from app.routes import golf as golf_routes
from app.routes.golf import (
    _assemble_completed_winner_field,
    _assemble_completed_winner_field_with_membership,
    _build_graded_tournament,
    _match_key,
    _round_outcome_in_field,
)


class _Outcome:
    def __init__(
        self,
        name: str,
        *,
        external_id: str | None = None,
        cur: float | None = None,
        opening: float | None = None,
        cal: float | None = None,
        is_winner: bool | None = False,
        resolution_source: str | None = None,
        american: int | None = None,
    ) -> None:
        self.name = name
        self.external_id = external_id or f"dg_{name.lower().replace(' ', '_')}"
        self.current_probability = cur
        self.opening_probability = opening
        self.calibration_probability = cal
        self.is_winner = is_winner
        self.resolution_source = resolution_source
        self.current_american_odds = american


class _Market:
    def __init__(
        self,
        mid: int,
        name: str,
        source: str,
        outcomes: list[_Outcome],
        *,
        status: str = "resolved",
        mutually_exclusive: bool = True,
        market_type: str | None = "field",
        commence_time: datetime | None = None,
        resolution_date: datetime | None = None,
        settled_at: datetime | None = None,
        market_metadata: dict | None = None,
    ) -> None:
        self.id = mid
        self.name = name
        self.source = source
        self.outcomes = outcomes
        self.external_id = f"{source}:{mid}"
        self.status = status
        self.mutually_exclusive = mutually_exclusive
        self.market_type = market_type
        self.commence_time = commence_time
        self.resolution_date = resolution_date
        self.settled_at = settled_at
        self.market_metadata = market_metadata or {}


def _simulate_datagolf_field_transition(
    outcomes_by_ext_id: dict[str, _Outcome],
    fresh_field: dict[str, tuple[str, float, bool]],
) -> list[_Outcome]:
    """Mirror ``tasks/datagolf.py`` upsert + stale-row null-out (lines 993 / 1591).

    Rows present in ``fresh_field`` receive their fresh ``current_probability``
    (and ``is_winner`` if settled). Absent rows keep their prior ``opening`` and
    ``calibration`` lines while ``current_probability`` is set to ``None``.
    """
    for ext_id, (name, prob, is_winner) in fresh_field.items():
        if ext_id in outcomes_by_ext_id:
            row = outcomes_by_ext_id[ext_id]
            row.name = name
            row.current_probability = prob
            row.is_winner = is_winner
        else:
            outcomes_by_ext_id[ext_id] = _Outcome(
                name,
                external_id=ext_id,
                cur=prob,
                opening=prob if prob > 0 else 0.01,
                cal=None,
                is_winner=is_winner,
            )

    fresh_ids = set(fresh_field.keys())
    for ext_id, row in outcomes_by_ext_id.items():
        if ext_id not in fresh_ids and row.current_probability is not None:
            row.current_probability = None
    return list(outcomes_by_ext_id.values())


def test_reused_board_excludes_absent_rows_and_keeps_returning_and_new_finishers():
    """Call 523: two invented consecutive fields on one reused DataGolf board."""
    board: dict[str, _Outcome] = {}

    # Field 1 (prior tournament): 8 absent-later entrants with high stale lines,
    # plus 4 returning entrants (who also appear in Field 2 after a brief drop).
    absent_names = [f"Prior Star {i:02d}" for i in range(8)]
    returning_names = [f"Returning Pro {i:02d}" for i in range(4)]
    field_1: dict[str, tuple[str, float, bool]] = {}
    for i, name in enumerate(absent_names):
        ext_id = f"dg_absent_{i:02d}"
        field_1[ext_id] = (name, 0.12 - i * 0.005, False)
    for i, name in enumerate(returning_names):
        ext_id = f"dg_return_{i:02d}"
        field_1[ext_id] = (name, 0.04, False)

    _simulate_datagolf_field_transition(board, field_1)
    # Give absent rows high stale calibration lines too (as left by a prior poll).
    for i in range(len(absent_names)):
        board[f"dg_absent_{i:02d}"].calibration_probability = 0.10

    # Intermediate poll drops 2 returning entrants (nulled out temporarily).
    mid_field = {
        k: (v.name, v.current_probability or 0.03, False)
        for k, v in board.items()
        if k not in ("dg_return_01", "dg_return_02")
    }
    _simulate_datagolf_field_transition(board, mid_field)
    assert board["dg_return_01"].current_probability is None
    assert board["dg_return_02"].current_probability is None

    # Field 2 (finished tournament): 20 new legitimate entrants (incl. winner)
    # plus all 4 returning entrants (including the 2 temporarily dropped ones).
    # None of the 8 absent Field-1 entrants are present.
    new_names = [f"Island Entrant {i:02d}" for i in range(20)]
    winner_name = "Island Entrant 05"
    field_2: dict[str, tuple[str, float, bool]] = {}
    for i, name in enumerate(new_names):
        ext_id = f"dg_new_{i:02d}"
        is_win = name == winner_name
        field_2[ext_id] = (name, 1.0 if is_win else 0.0, is_win)
    for i, name in enumerate(returning_names):
        ext_id = f"dg_return_{i:02d}"
        field_2[ext_id] = (name, 0.0, False)

    outcomes = _simulate_datagolf_field_transition(board, field_2)
    assert all(board[f"dg_absent_{i:02d}"].current_probability is None for i in range(8))
    assert all(board[f"dg_absent_{i:02d}"].opening_probability is not None for i in range(8))

    dg_mkt = _Market(9001, "Harbor Classic - Winner", "datagolf", outcomes)
    # Kalshi also wrongly lists one absent prior-week golfer; because DataGolf's
    # active Field-2 roster has 24 entrants (>= 20) and excludes Prior Star 00,
    # Kalshi must not smuggle Prior Star 00 back into the finished list either.
    kalshi_mkt = _Market(
        9002,
        "Harbor Classic Winner",
        "kalshi",
        [
            _Outcome("Prior Star 00", external_id="k_abs_0", cur=0.0, opening=0.09),
            _Outcome(winner_name, external_id="k_win", cur=1.0, opening=0.02, is_winner=True),
        ],
    )

    golfers, *_ = _assemble_completed_winner_field([dg_mkt, kalshi_mkt])
    names = {g["name"] for g in golfers}

    expected_field = set(new_names) | set(returning_names)
    assert names == expected_field
    assert len(golfers) == 24
    for absent in absent_names:
        assert absent not in names
    assert golfers[0]["name"] == winner_name
    assert golfers[0]["rank"] == 1
    assert golfers[0]["probability"] == 1.0
    assert all(g["probability"] == 0.0 for g in golfers[1:])


def test_legacy_all_none_settled_datagolf_market_keeps_opening_fallback():
    """Backward-compatibility guard: when every DataGolf row is None, keep fallback."""
    legacy_names = [f"Legacy Pro {i:02d}" for i in range(22)]
    outcomes = [
        _Outcome(
            name,
            cur=None,
            opening=0.08 if i == 1 else 0.03,
            cal=0.09 if i == 1 else 0.02,
            is_winner=(i == 0),
        )
        for i, name in enumerate(legacy_names)
    ]
    dg_mkt = _Market(9003, "Bay Classic - Winner", "datagolf", outcomes)

    golfers, *_ = _assemble_completed_winner_field([dg_mkt])
    assert {g["name"] for g in golfers} == set(legacy_names)
    assert golfers[0]["name"] == "Legacy Pro 00"
    assert golfers[0]["probability"] == 1.0
    # Runner-up ordering still uses pre-settlement calibration/opening signal.
    assert golfers[1]["name"] == "Legacy Pro 01"
    assert golfers[1]["probability"] == 0.0


def test_non_datagolf_all_or_mixed_none_market_unchanged():
    """Fix is scoped strictly to DataGolf markets that carry active current prices."""
    kalshi_outcomes = [
        _Outcome(f"Tour Entrant {i:02d}", cur=None, opening=0.05, is_winner=(i == 0))
        for i in range(20)
    ] + [_Outcome("Unpriced Entrant", cur=None, opening=0.04)]
    kalshi_outcomes[1].current_probability = 0.0
    kalshi_mkt = _Market(9004, "Coast Invitational Winner", "kalshi", kalshi_outcomes)

    golfers, *_ = _assemble_completed_winner_field([kalshi_mkt])
    names = {g["name"] for g in golfers}
    assert "Unpriced Entrant" in names
    assert len(golfers) == 21


def test_officially_graded_finishers_with_cleared_price_remain_in_graded_tournament():
    """Checker 7929845974: confirmed grades survive cleared current_probability."""
    start_dt = datetime(2020, 1, 15, tzinfo=timezone.utc)
    end_dt = datetime(2020, 1, 18, tzinfo=timezone.utc)
    schedule = {"start_date": "2020-01-15", "end_date": "2020-01-18"}

    for auth_src in ("datagolf_settlement", "leaderboard", "api_settlement"):
        for clear_target in ("winner", "non_winner"):
            outcomes = []
            for i in range(120):
                is_win = i == 0
                cur = 1.0 if is_win else 0.0
                if (clear_target == "winner" and i == 0) or (clear_target == "non_winner" and i == 1):
                    cur = None
                outcomes.append(
                    _Outcome(
                        f"Finisher {i:03d}",
                        external_id=f"dg_fin_{i:03d}",
                        cur=cur,
                        opening=0.05 if i == 0 else 0.008,
                        is_winner=is_win,
                        resolution_source=auth_src,
                    )
                )
            # Stale prior-field rows must still be excluded (both ungraded and unauthoritative).
            outcomes.append(
                _Outcome(
                    "Stale Ungraded",
                    external_id="dg_stale_1",
                    cur=None,
                    opening=0.12,
                    is_winner=None,
                    resolution_source=None,
                )
            )
            outcomes.append(
                _Outcome(
                    "Stale Unauthoritative",
                    external_id="dg_stale_2",
                    cur=None,
                    opening=0.11,
                    is_winner=False,
                    resolution_source=None,
                )
            )
            dg_mkt = _Market(
                9010,
                "Harbor Classic - Winner",
                "datagolf",
                outcomes,
                status="resolved",
                mutually_exclusive=True,
                market_type="field",
                commence_time=start_dt,
                resolution_date=end_dt,
                settled_at=end_dt,
            )

            built = _build_graded_tournament("harbor-classic", [dg_mkt], schedule)
            assert built is not None, (auth_src, clear_target)
            all_golfers = built["_all_golfers"]
            all_names = {g["name"] for g in all_golfers}
            key = (auth_src, clear_target)
            assert len(all_golfers) == 120, key
            assert built["champion"] == "Finisher 000", key
            assert built["champion"] in all_names, key
            assert built["golfers"][0]["name"] == "Finisher 000", key
            assert built["golfers"][0]["won"] is True, key
            assert built["golfers"][0]["is_winner"] is True, key
            assert built["golfers"][0]["probability"] == 1.0, key
            assert "Finisher 001" in all_names, key
            assert "Stale Ungraded" not in all_names, key
            assert "Stale Unauthoritative" not in all_names, key


def test_threshold_crossing_preserves_outside_winner_exclusion_without_broadening_sparse_fields():
    """Coordinator 7931058979: dropping stale rows must not disable the >=20 field filter."""
    # 19 current + 1 stale opening-only (= 20 pre-drop, 19 post-drop) AND
    # 20 current + 1 stale opening-only (= 21 pre-drop, 20 post-drop), both source orders.
    for current_count in (19, 20):
        for order in (("datagolf", "kalshi"), ("kalshi", "datagolf")):
            key = (current_count, order)
            dg_outcomes = [
                _Outcome(
                    f"Current Golfer {i:02d}",
                    external_id=f"dg_cur_{i:02d}",
                    cur=1.0 if i == 0 else 0.0,
                    opening=0.05 if i == 0 else 0.02,
                    is_winner=(i == 0),
                    resolution_source="datagolf_settlement",
                )
                for i in range(current_count)
            ]
            dg_outcomes.append(
                _Outcome(
                    "Absent Prior Golfer",
                    external_id="dg_absent",
                    cur=None,
                    opening=0.09,
                    is_winner=None,
                    resolution_source=None,
                )
            )
            dg_mkt = _Market(9020, "Cutoff Classic - Winner", "datagolf", dg_outcomes)
            kalshi_mkt = _Market(
                9021,
                "Cutoff Classic Winner",
                "kalshi",
                [
                    _Outcome("Absent Prior Golfer", external_id="k_abs", cur=0.0, opening=0.09),
                    _Outcome(
                        "Outside Graded Winner",
                        external_id="k_out_win",
                        cur=1.0,
                        opening=0.04,
                        is_winner=True,
                        resolution_source="api_settlement",
                    ),
                ],
            )
            mkts = [dg_mkt, kalshi_mkt] if order == ("datagolf", "kalshi") else [kalshi_mkt, dg_mkt]
            golfers, *_ = _assemble_completed_winner_field(mkts)
            names = {g["name"] for g in golfers}
            assert len(golfers) == current_count, key
            assert "Absent Prior Golfer" not in names, key
            assert "Outside Graded Winner" not in names, key
            winners = [g["name"] for g in golfers if g.get("won")]
            assert winners == ["Current Golfer 00"], key
            assert golfers[0]["name"] == "Current Golfer 00", key
            assert golfers[0]["probability"] == 1.0, key

    # Sparse-field control: 18 current + 1 stale opening-only (= 19 pre-drop < 20).
    # The stale DataGolf row itself is still dropped, while the >=20 cross-source
    # filter does NOT broaden to sparse fields (matches master).
    for order in (("datagolf", "kalshi"), ("kalshi", "datagolf")):
        key = ("sparse_18", order)
        dg_outcomes = [
            _Outcome(
                f"Sparse Golfer {i:02d}",
                external_id=f"dg_sp_{i:02d}",
                cur=1.0 if i == 0 else 0.0,
                opening=0.05 if i == 0 else 0.02,
                is_winner=(i == 0),
                resolution_source="datagolf_settlement",
            )
            for i in range(18)
        ] + [
            _Outcome(
                "Sparse Stale Only",
                external_id="dg_sp_stale",
                cur=None,
                opening=0.08,
                is_winner=None,
                resolution_source=None,
            )
        ]
        dg_mkt = _Market(9022, "Sparse Classic - Winner", "datagolf", dg_outcomes)
        kalshi_mkt = _Market(
            9023,
            "Sparse Classic Winner",
            "kalshi",
            [
                _Outcome(
                    "Sparse External Entrant",
                    external_id="k_sp_ext",
                    cur=0.0,
                    opening=0.03,
                    is_winner=False,
                    resolution_source="api_settlement",
                )
            ],
        )
        mkts = [dg_mkt, kalshi_mkt] if order == ("datagolf", "kalshi") else [kalshi_mkt, dg_mkt]
        golfers, *_ = _assemble_completed_winner_field(mkts)
        names = {g["name"] for g in golfers}
        assert "Sparse Stale Only" not in names, key
        assert "Sparse External Entrant" in names, key
        assert len(golfers) == 19, key


def test_round_field_filter_retains_authoritative_membership_across_cutoff():
    """Checker 7931323112: round-market filter preserves authoritative membership when 20+ -> <20."""
    def _apply_round_filter(
        golfers: list[dict],
        market_sources: list[str],
        authoritative_field_applied: bool,
        round_outcomes: list[_Outcome],
    ) -> list[str]:
        has_authoritative_field = "datagolf" in market_sources
        field_keys = (
            {k for k in (_match_key(g.get("name", "")) for g in golfers) if k}
            if has_authoritative_field
            else set()
        )
        apply_field_filter = has_authoritative_field and bool(
            field_keys
            and (len(field_keys) >= 20 or authoritative_field_applied is True)
        )
        return [
            o.name
            for o in round_outcomes
            if _round_outcome_in_field(o.name, bool(o.is_winner), field_keys, apply_field_filter)
        ]

    # Conflicting winners keep _build_graded_tournament returning None;
    # stale rows cross the 20 cutoff: (19+1 opening), (18+2 opening), (19+1 calibration).
    for current_count, stale_specs in (
        (19, [("Absent Opener", 0.09, None)]),
        (18, [("Absent Opener A", 0.09, None), ("Absent Opener B", 0.08, None)]),
        (19, [("Absent Calib Only", None, 0.10)]),
    ):
        key = (current_count, stale_specs)
        dg_outcomes = [
            _Outcome(
                f"Alpha Golfer {chr(65 + i)}",
                external_id=f"dg_a_{i:02d}",
                cur=1.0 if i == 0 else 0.0,
                opening=0.05 if i == 0 else 0.02,
                is_winner=(i == 0),
                resolution_source="datagolf_settlement",
            )
            for i in range(current_count)
        ] + [
            _Outcome(
                s_name,
                external_id=f"dg_stale_{idx}",
                cur=None,
                opening=s_open,
                cal=s_cal,
                is_winner=None,
                resolution_source=None,
            )
            for idx, (s_name, s_open, s_cal) in enumerate(stale_specs)
        ]
        dg_mkt = _Market(9030, "Round Cutoff Classic - Winner", "datagolf", dg_outcomes)
        kalshi_win = _Market(
            9031,
            "Round Cutoff Classic Winner",
            "kalshi",
            [
                _Outcome(
                    "Zeta Outside Winner",
                    external_id="k_zeta",
                    cur=1.0,
                    opening=0.04,
                    is_winner=True,
                    resolution_source="api_settlement",
                )
            ],
        )
        golfers, _, _, sources, auth_applied = _assemble_completed_winner_field_with_membership(
            [dg_mkt, kalshi_win]
        )
        assert auth_applied is True, key
        assert len(golfers) == current_count, key

        # Ungraded Kalshi round market: outsider at 0.89 must be excluded; .08 & .03 stay.
        round_ungraded = [
            _Outcome("Omega Outsider", external_id="r_out", cur=0.89, is_winner=None),
            _Outcome("Alpha Golfer A", external_id="r_a", cur=0.08, is_winner=None),
            _Outcome("Alpha Golfer B", external_id="r_b", cur=0.03, is_winner=None),
        ]
        kept = _apply_round_filter(golfers, sources, auth_applied, round_ungraded)
        assert kept == ["Alpha Golfer A", "Alpha Golfer B"], key

        # Graded round-winner exception stays preserved.
        round_graded = [
            _Outcome("Omega Outsider", external_id="r_out", cur=0.89, is_winner=False),
            _Outcome("Alpha Golfer A", external_id="r_a", cur=0.08, is_winner=False),
            _Outcome("Alpha Golfer B", external_id="r_b", cur=0.03, is_winner=True),
        ]
        kept_graded = _apply_round_filter(golfers, sources, auth_applied, round_graded)
        assert kept_graded == ["Alpha Golfer A", "Alpha Golfer B"], key

        round_outside_graded = [
            _Outcome("Omega Outsider", external_id="r_out", cur=0.89, is_winner=True),
            _Outcome("Alpha Golfer A", external_id="r_a", cur=0.08, is_winner=False),
        ]
        kept_out_graded = _apply_round_filter(golfers, sources, auth_applied, round_outside_graded)
        assert kept_out_graded == ["Omega Outsider", "Alpha Golfer A"], key

    # Sparse 16+1 control (< 20 pre-drop): authoritative_field_applied stays False,
    # so outsider is not newly filtered (matches master).
    dg_sparse = [
        _Outcome(
            f"Sparse Entrant {chr(65 + i)}",
            external_id=f"dg_sp_{i:02d}",
            cur=1.0 if i == 0 else 0.0,
            opening=0.05,
            is_winner=(i == 0),
            resolution_source="datagolf_settlement",
        )
        for i in range(16)
    ] + [
        _Outcome(
            "Sparse Absent Row",
            external_id="dg_sp_abs",
            cur=None,
            opening=0.09,
            is_winner=None,
            resolution_source=None,
        )
    ]
    golfers_sp, _, _, sources_sp, auth_sp = _assemble_completed_winner_field_with_membership(
        [_Market(9032, "Tiny Classic - Winner", "datagolf", dg_sparse)]
    )
    assert auth_sp is False
    kept_sp = _apply_round_filter(
        golfers_sp,
        sources_sp,
        auth_sp,
        [
            _Outcome("Omega Outsider", external_id="r_out", cur=0.89, is_winner=None),
            _Outcome("Sparse Entrant A", external_id="r_a", cur=0.08, is_winner=None),
        ],
    )
    assert kept_sp == ["Omega Outsider", "Sparse Entrant A"]


def test_round_field_filter_preserves_combined_roster_cutoff_18_plus_1_plus_1():
    """Checker 7932368462: 18 DG + 1 stale DG + 1 Kalshi graded winner (20 -> 19)."""
    def _apply_round_filter(
        golfers: list[dict],
        market_sources: list[str],
        authoritative_field_applied: bool,
        round_outcomes: list[_Outcome],
    ) -> list[str]:
        has_authoritative_field = "datagolf" in market_sources
        field_keys = (
            {k for k in (_match_key(g.get("name", "")) for g in golfers) if k}
            if has_authoritative_field
            else set()
        )
        apply_field_filter = has_authoritative_field and bool(
            field_keys
            and (len(field_keys) >= 20 or authoritative_field_applied is True)
        )
        return [
            o.name
            for o in round_outcomes
            if _round_outcome_in_field(o.name, bool(o.is_winner), field_keys, apply_field_filter)
        ]

    # 18 current DataGolf entrants + 1 stale opening-only row + 1 different Kalshi winner:
    # combined pre-drop roster is 20, post-drop roster is 19. Round filter MUST stay active.
    for order in (("datagolf", "kalshi"), ("kalshi", "datagolf")):
        dg_18 = [
            _Outcome(
                f"Bravo Golfer {chr(65 + i)}",
                external_id=f"dg_b_{i:02d}",
                cur=1.0 if i == 0 else 0.0,
                opening=0.05 if i == 0 else 0.02,
                is_winner=(i == 0),
                resolution_source="datagolf_settlement",
            )
            for i in range(18)
        ] + [
            _Outcome(
                "Absent Combined Opener",
                external_id="dg_b_stale",
                cur=None,
                opening=0.09,
                is_winner=None,
                resolution_source=None,
            )
        ]
        dg_mkt = _Market(9040, "Combined Cutoff Classic - Winner", "datagolf", dg_18)
        kalshi_mkt = _Market(
            9041,
            "Combined Cutoff Classic Winner",
            "kalshi",
            [
                _Outcome(
                    "Different Kalshi Winner",
                    external_id="k_diff_win",
                    cur=1.0,
                    opening=0.04,
                    is_winner=True,
                    resolution_source="api_settlement",
                )
            ],
        )
        mkts = [dg_mkt, kalshi_mkt] if order == ("datagolf", "kalshi") else [kalshi_mkt, dg_mkt]
        golfers, _, _, sources, round_filter = _assemble_completed_winner_field_with_membership(mkts)
        assert round_filter is True, order
        assert len(golfers) == 19, order
        assert "Absent Combined Opener" not in {g["name"] for g in golfers}, order

        round_ungraded = [
            _Outcome("Omega Outsider", external_id="r_out", cur=0.89, is_winner=None),
            _Outcome("Bravo Golfer A", external_id="r_a", cur=0.08, is_winner=None),
            _Outcome("Bravo Golfer B", external_id="r_b", cur=0.03, is_winner=None),
        ]
        assert _apply_round_filter(golfers, sources, round_filter, round_ungraded) == [
            "Bravo Golfer A",
            "Bravo Golfer B",
        ], order

        round_confirmed = [
            _Outcome("Omega Outsider", external_id="r_out", cur=0.89, is_winner=False),
            _Outcome("Bravo Golfer A", external_id="r_a", cur=0.08, is_winner=False),
            _Outcome("Bravo Golfer B", external_id="r_b", cur=0.03, is_winner=True),
        ]
        assert _apply_round_filter(golfers, sources, round_filter, round_confirmed) == [
            "Bravo Golfer A",
            "Bravo Golfer B",
        ], order

    # Sparse control: 17 current + 1 stale + 1 Kalshi winner (19 combined pre-drop, 18 post-drop).
    # Round filter MUST stay off (matching master).
    dg_17 = [
        _Outcome(
            f"Sparse Combined {chr(65 + i)}",
            external_id=f"dg_sc_{i:02d}",
            cur=1.0 if i == 0 else 0.0,
            opening=0.05 if i == 0 else 0.02,
            is_winner=(i == 0),
            resolution_source="datagolf_settlement",
        )
        for i in range(17)
    ] + [
        _Outcome(
            "Sparse Absent Opener",
            external_id="dg_sc_stale",
            cur=None,
            opening=0.09,
            is_winner=None,
            resolution_source=None,
        )
    ]
    golfers_17, _, _, sources_17, round_filter_17 = _assemble_completed_winner_field_with_membership(
        [
            _Market(9042, "Sparse Combined Classic - Winner", "datagolf", dg_17),
            _Market(
                9043,
                "Sparse Combined Classic Winner",
                "kalshi",
                [
                    _Outcome(
                        "Sparse Kalshi Winner",
                        external_id="k_sc_win",
                        cur=1.0,
                        opening=0.04,
                        is_winner=True,
                        resolution_source="api_settlement",
                    )
                ],
            ),
        ]
    )
    assert round_filter_17 is False
    assert len(golfers_17) == 18
    assert _apply_round_filter(
        golfers_17,
        sources_17,
        round_filter_17,
        [
            _Outcome("Omega Outsider", external_id="r_out", cur=0.89, is_winner=None),
            _Outcome("Sparse Combined A", external_id="r_a", cur=0.08, is_winner=None),
        ],
    ) == ["Omega Outsider", "Sparse Combined A"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("current_count", "expected_internal"),
    [(16, False), (19, True), (20, True)],
)
async def test_get_golf_cached_strips_internal_authoritative_field_flag(
    monkeypatch, current_count: int, expected_internal: bool
):
    """Checker 7932368462: _authoritative_field_applied stays internal on category reads."""
    dg_outcomes = [
        _Outcome(
            f"Graded Entrant {i:02d}",
            external_id=f"dg_g_{i:02d}",
            cur=1.0 if i == 0 else 0.0,
            opening=0.05 if i == 0 else 0.02,
            is_winner=(i == 0),
            resolution_source="datagolf_settlement",
        )
        for i in range(current_count)
    ] + [
        _Outcome(
            "Graded Stale Opener",
            external_id="dg_g_stale",
            cur=None,
            opening=0.09,
            is_winner=None,
            resolution_source=None,
        )
    ]
    mkt = _Market(
        9050 + current_count,
        "Flag Strip Classic - Winner",
        "datagolf",
        dg_outcomes,
    )
    mkt.status = "resolved"
    mkt.mutually_exclusive = True
    mkt.market_type = "field"
    mkt.commence_time = datetime(2025, 5, 1, 12, 0, tzinfo=timezone.utc)
    mkt.resolution_date = datetime(2025, 5, 4, 22, 0, tzinfo=timezone.utc)
    mkt.settled_at = datetime(2025, 5, 4, 22, 0, tzinfo=timezone.utc)
    entry = _build_graded_tournament(
        "flag_strip_classic",
        [mkt],
        {
            "start_date": "2025-05-01",
            "end_date": "2025-05-04",
            "status": "completed",
        },
    )
    assert entry is not None
    assert entry["_authoritative_field_applied"] is expected_internal

    raw_payload = {
        "tournaments": [entry],
        "biggest_movers": [],
        "upcoming_events": [],
        "current_event": dict(entry),
        "total_tournaments": 1,
        "total_golfers": len(entry["golfers"]),
        "pga_schedule": None,
    }
    cached_json = json.dumps(raw_payload, default=str)

    # 1) Cache-miss path: get_golf retains the flag internally, get_golf_cached strips it.
    class _FakeRedisMiss:
        async def get(self, _key):
            return None

        async def set(self, _key, _body, ex=None):
            return None

        async def aclose(self):
            return None

    import app.tasks.redis_state as redis_state_mod
    import app.utils.golf_card_snapshot as snapshot_mod

    monkeypatch.setattr(redis_state_mod, "get_async_redis_client", lambda: _FakeRedisMiss())
    monkeypatch.setattr(snapshot_mod, "stamp_card_payload", lambda _p: [])
    monkeypatch.setattr(
        golf_routes,
        "get_golf",
        AsyncMock(
            return_value={
                **raw_payload,
                "tournaments": [dict(entry)],
                "current_event": dict(entry),
            }
        ),
    )
    miss_resp = await golf_routes.get_golf_cached(db=None)
    assert "_authoritative_field_applied" not in miss_resp["tournaments"][0]
    assert "_authoritative_field_applied" not in miss_resp["current_event"]
    # Internal dict produced by _build_graded_tournament remains intact.
    assert entry["_authoritative_field_applied"] is expected_internal

    # 2) Cache-hit path: cached JSON carrying the flag from get_golf is also stripped.
    class _FakeRedisHit:
        async def get(self, _key):
            return cached_json

        async def aclose(self):
            return None

    monkeypatch.setattr(redis_state_mod, "get_async_redis_client", lambda: _FakeRedisHit())
    hit_resp = await golf_routes.get_golf_cached(db=None)
    assert "_authoritative_field_applied" not in hit_resp["tournaments"][0]
    assert "_authoritative_field_applied" not in hit_resp["current_event"]





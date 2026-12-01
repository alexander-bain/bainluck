"""Guards for Ruling 487: A (#14022): finished-game one-step ladder thinning in assembly."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routes import events as events_route

UTC = timezone.utc


def _make_result(scalar=None, rows=None, all_rows=None):
    rows = rows if rows is not None else []
    all_rows_val = all_rows if all_rows is not None else []
    return SimpleNamespace(
        scalar_one_or_none=lambda: scalar,
        scalars=lambda: SimpleNamespace(all=lambda: rows),
        all=lambda: all_rows_val,
    )


def _make_nfl_event(
    *,
    id: int = 15176004,
    status: str = "completed",
    box_players: dict[str, dict] | None = None,
) -> SimpleNamespace:
    now = datetime.now(UTC)
    if status == "completed":
        commence = now - timedelta(hours=5)
        completed = now - timedelta(hours=1)
        box = (
            {"source": "espn", "players": box_players}
            if box_players is not None
            else None
        )
    elif status == "in_progress":
        commence = now - timedelta(hours=1)
        completed = None
        box = {"source": "espn", "live": True, "players": box_players} if box_players else None
    else:
        commence = now + timedelta(hours=3)
        completed = None
        box = None

    return SimpleNamespace(
        id=id,
        sport_id=10,
        sport=SimpleNamespace(key="americanfootball_nfl"),
        external_id=f"nfl-{id}",
        home_team_id=None,
        away_team_id=None,
        home_team_name="Cincinnati Bengals",
        away_team_name="New Orleans Saints",
        commence_time=commence,
        status=status,
        home_score=19 if status != "scheduled" else None,
        away_score=9 if status != "scheduled" else None,
        score_source="espn" if status != "scheduled" else None,
        score_observed_at=now - timedelta(minutes=1) if status != "scheduled" else None,
        opening_home_probability=None,
        opening_away_probability=None,
        opening_home_spread=None,
        opening_over_under=None,
        opening_favorite=None,
        closing_home_probability=None,
        closing_away_probability=None,
        closing_home_spread=None,
        closing_home_spread_odds=None,
        closing_away_spread_odds=None,
        closing_over_under=None,
        closing_over_odds=None,
        closing_under_odds=None,
        raw_ei=None,
        ei_metadata=None,
        ei_computed_at=None,
        llm_gender=None,
        llm_level=None,
        llm_league="NFL",
        llm_importance=None,
        home_team_normalized=None,
        away_team_normalized=None,
        home_team_alt_names=None,
        away_team_alt_names=None,
        espn_id=f"4017{id}",
        venue_id=None,
        broadcast_info=None,
        game_clock="0:00" if status == "completed" else ("4:12" if status == "in_progress" else None),
        period="Final" if status == "completed" else ("2nd Quarter" if status == "in_progress" else None),
        espn_win_prob_home=None,
        win_probability_sources=None,
        win_probability_sources_rev=0,
        statpal_fixture_id=None,
        statpal_end_time=None,
        commence_time_source="schedule",
        completed_at=completed,
        box_score_data=box,
        event_tags=None,
        tournament_seed_home=None,
        tournament_seed_away=None,
        tournament_region=None,
        tournament_round=None,
        tournament_type=None,
        is_tournament_game=False,
        created_at=commence - timedelta(days=2),
        fold_into_event_id=None,
    )


def _make_market(
    *,
    id: int,
    name: str,
    external_id: str,
    event_id: int = 15176004,
    status: str = "settled",
    source: str = "kalshi",
) -> SimpleNamespace:
    ts = datetime.now(UTC) - timedelta(hours=1)
    return SimpleNamespace(
        id=id,
        name=name,
        description=None,
        external_id=external_id,
        event_id=event_id,
        category="game_prop",
        status=status,
        source=source,
        sport_id=10,
        llm_sport_category="football",
        llm_gender=None,
        llm_level=None,
        llm_league=None,
        canonical_market_key=None,
        category_tags=None,
        market_tags=None,
        commence_time=ts,
        resolution_date=None,
        expiration_time=None,
        settled_at=ts if status == "settled" else None,
        group_id=None,
        group_type=None,
        group_position=None,
        market_tier=1,
        market_type=None,
        market_metadata=None,
        mutually_exclusive=False,
        image_url=None,
        image_width=None,
        image_height=None,
        hook_description=None,
        hook_generated_at=None,
        hook_leader_at_generation=None,
        is_editorial_recall=False,
        curation_score_adj=None,
        volume=1000.0,
        volume_24h=500.0,
        max_movement_24h=None,
        open_interest=None,
        liquidity=None,
        volume_updated_at=ts,
        created_at=ts,
        updated_at=ts,
    )


def _make_prop_outcome(
    *,
    id: int,
    market_id: int,
    player: str,
    threshold: int,
    actual: float | None = None,
    settled: bool = True,
    live_prob: float = 0.50,
    resolution_source: str | None = "api_settlement",
    prob_override: float | None = None,
) -> SimpleNamespace:
    ts = datetime.now(UTC) - timedelta(minutes=10)
    if prob_override is not None:
        prob = prob_override
        is_winner = None if not settled else (actual >= threshold if actual is not None else None)
    elif settled and actual is not None:
        won = actual >= threshold
        prob = 1.0 if won else 0.0
        is_winner = won
    else:
        prob = live_prob
        is_winner = None
        resolution_source = None
    return SimpleNamespace(
        id=id,
        market_id=market_id,
        name=f"{player}: {threshold}+",
        team_id=None,
        current_probability=prob,
        current_american_odds=None,
        current_yes_bid=prob,
        current_yes_ask=prob,
        opening_probability=0.5,
        opening_american_odds=None,
        opening_captured_at=None,
        calibration_probability=None,
        probability_change_24h=None,
        rank=None,
        rank_change_24h=None,
        opening_source=None,
        is_winner=is_winner,
        resolution_source=resolution_source,
        external_id=f"out-{id}",
        volume=500.0,
        last_updated=ts,
        price_changed_at=ts,
        volume_24h=250.0,
        volume_24h_at=ts,
    )


def _mock_db(event: SimpleNamespace, markets: list, outcomes: list, *, team_rows: list | None = None):
    side_effects = [
        _make_result(scalar=event),
        _make_result(),  # serve-fold lookup
        _make_result(rows=[]),  # folded_event_ids
        _make_result(rows=markets),  # linked markets
        _make_result(all_rows=[]),  # unlinked futures query
        _make_result(rows=[]),  # unlinked markets
        _make_result(rows=outcomes),  # outcomes
        _make_result(all_rows=[]),  # latest_observed_at
        _make_result(all_rows=team_rows or []),  # team roster enrichment
    ]
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=side_effects)
    return db


def _extract_thresholds(payload: dict, player_substr: str, *, source_market_id: int | None = None) -> list[int]:
    out = []
    for row in payload["player_props"]:
        if player_substr.lower() not in (row.get("outcome_name") or "").lower():
            continue
        if source_market_id is not None and row.get("_market_id") != source_market_id:
            continue
        thr = row.get("threshold")
        if thr is not None:
            out.append(int(thr))
    return sorted(out)


@pytest.mark.asyncio
async def test_finished_one_step_with_sibling_round_ladder_keeps_only_result_bracket_and_skips_grading_dropped_steps():
    """601-step 15176004 shape with sibling round ladder keeps only {141, 142} on 1-step market and never grades dropped rungs."""
    event = _make_nfl_event(
        status="completed",
        box_players={"Joe Burrow": {"passing yards": 141}},
    )
    sibling_milestones = [125, 150, 175, 200, 225, 250, 275, 300, 325, 350, 375, 400]
    sibling_set = set(sibling_milestones)
    mkt_round = _make_market(
        id=72433839,
        name="New Orleans Saints vs Cincinnati Bengals: Passing Yards",
        external_id="KXNFLPASSYDS-26NOV29NOSCIN-JOEBURROW",
    )
    mkt_one_step = _make_market(
        id=73228938,
        name="New Orleans Saints vs Cincinnati Bengals: Passing Yards",
        external_id="KXNFLANYPASSYDS-26NOV29NOSCIN-JOEBURROW",
    )

    outcomes = [
        _make_prop_outcome(
            id=1000 + thr,
            market_id=mkt_round.id,
            player="Joe Burrow",
            threshold=thr,
            actual=141,
        )
        for thr in sibling_milestones
    ] + [
        _make_prop_outcome(
            id=10000 + thr,
            market_id=mkt_one_step.id,
            player="Joe Burrow",
            threshold=thr,
            actual=141,
        )
        for thr in range(1, 602)
        if thr not in sibling_set
    ]

    real_grade = events_route._grade_settled_prop
    grade_calls = 0

    def _spy_grade(*args, **kwargs):
        nonlocal grade_calls
        grade_calls += 1
        return real_grade(*args, **kwargs)

    db = _mock_db(event, [mkt_round, mkt_one_step], outcomes)
    with patch.object(events_route, "_grade_settled_prop", side_effect=_spy_grade):
        payload, _, _ = await events_route._build_game_markets(event.id, db, skip_opening_validity=True)

    assert _extract_thresholds(payload, "Joe Burrow", source_market_id=mkt_one_step.id) == [141, 142]
    assert _extract_thresholds(payload, "Joe Burrow", source_market_id=mkt_round.id) == sibling_milestones
    assert grade_calls == len(sibling_milestones) + 2

    by_thr = {int(r["threshold"]): r for r in payload["player_props"]}
    assert by_thr[141]["hit"] is True
    assert by_thr[141]["actual"] == 141
    assert by_thr[142]["hit"] is False
    assert by_thr[142]["actual"] == 141

    # Result bracket also holds in props_script.
    script_labels = {r["label"]: r for r in payload["props_script"]}
    assert script_labels["Joe Burrow: 141+"]["graded_result"] == "hit"
    assert script_labels["Joe Burrow: 142+"]["graded_result"] == "miss"


@pytest.mark.asyncio
async def test_finished_standalone_one_step_ladder_keeps_every_tenth_and_bracket():
    """Without a venue round-number ladder, keep every tenth step alongside the two bracket steps."""
    event = _make_nfl_event(
        status="completed",
        box_players={"Travis Etienne Jr.": {"rushing yards": 47}},
    )
    mkt = _make_market(
        id=73228896,
        name="New Orleans Saints vs Cincinnati Bengals: Rushing Yards",
        external_id="KXNFLANYRSHYDS-26NOV29NOSCIN",
    )
    outcomes = [
        _make_prop_outcome(
            id=2000 + thr,
            market_id=mkt.id,
            player="Travis Etienne Jr.",
            threshold=thr,
            actual=47,
        )
        for thr in range(1, 101)
    ]
    db = _mock_db(event, [mkt], outcomes)
    payload, _, _ = await events_route._build_game_markets(event.id, db, skip_opening_validity=True)

    kept = _extract_thresholds(payload, "Travis Etienne Jr.")
    expected = sorted(set(range(10, 101, 10)) | {47, 48})
    assert kept == expected
    by_thr = {int(r["threshold"]): r for r in payload["player_props"]}
    assert by_thr[47]["hit"] is True
    assert by_thr[48]["hit"] is False


@pytest.mark.asyncio
async def test_finished_ladder_result_on_round_number_keeps_both_sides_without_duplicates():
    """When the player's actual stat sits on a round number (50), both 50+ (cleared) and 51+ (not cleared) stay with no duplicates."""
    event_standalone = _make_nfl_event(
        status="completed",
        box_players={"Chase Brown": {"rushing yards": 50}},
    )
    mkt_alone = _make_market(
        id=81001,
        name="New Orleans Saints vs Cincinnati Bengals: Rushing Yards",
        external_id="KXNFLANYRSHYDS-26NOV29NOSCIN",
    )
    outcomes_alone = [
        _make_prop_outcome(
            id=3000 + thr,
            market_id=mkt_alone.id,
            player="Chase Brown",
            threshold=thr,
            actual=50,
        )
        for thr in range(1, 101)
    ]
    payload_alone, _, _ = await events_route._build_game_markets(
        event_standalone.id, _mock_db(event_standalone, [mkt_alone], outcomes_alone), skip_opening_validity=True
    )
    kept_alone = _extract_thresholds(payload_alone, "Chase Brown")
    assert kept_alone == sorted(set(range(10, 101, 10)) | {50, 51})
    assert len(kept_alone) == len(set(kept_alone))
    by_thr_alone = {int(r["threshold"]): r for r in payload_alone["player_props"]}
    assert by_thr_alone[50]["hit"] is True
    assert by_thr_alone[51]["hit"] is False

    # Now with a sibling venue round ladder carrying [25, 50, 75, 100]:
    # 1-step ladder holds all other integers (49, 51, ...). Sibling keeps 50+ and
    # 1-step keeps 51+ (plus 49+), so the player's combined card brackets 50+ cleared / 51+ not cleared.
    event_sibling = _make_nfl_event(
        status="completed",
        box_players={"Chase Brown": {"rushing yards": 50}},
    )
    sibling_thrs = [25, 50, 75, 100]
    mkt_round = _make_market(
        id=81002,
        name="New Orleans Saints vs Cincinnati Bengals: Rushing Yards",
        external_id="KXNFLRSHYDS-26NOV29NOSCIN",
    )
    mkt_one = _make_market(
        id=81003,
        name="New Orleans Saints vs Cincinnati Bengals: Rushing Yards",
        external_id="KXNFLANYRSHYDS-26NOV29NOSCIN",
    )
    outcomes_sibling = [
        _make_prop_outcome(
            id=4000 + thr,
            market_id=mkt_round.id,
            player="Chase Brown",
            threshold=thr,
            actual=50,
        )
        for thr in sibling_thrs
    ] + [
        _make_prop_outcome(
            id=5000 + thr,
            market_id=mkt_one.id,
            player="Chase Brown",
            threshold=thr,
            actual=50,
        )
        for thr in range(1, 101)
        if thr not in set(sibling_thrs)
    ]
    payload_sib, _, _ = await events_route._build_game_markets(
        event_sibling.id,
        _mock_db(event_sibling, [mkt_round, mkt_one], outcomes_sibling),
        skip_opening_validity=True,
    )
    assert _extract_thresholds(payload_sib, "Chase Brown", source_market_id=mkt_one.id) == [49, 51]
    assert _extract_thresholds(payload_sib, "Chase Brown", source_market_id=mkt_round.id) == sibling_thrs
    cleared = [int(r["threshold"]) for r in payload_sib["player_props"] if r.get("hit") is True]
    not_cleared = [int(r["threshold"]) for r in payload_sib["player_props"] if r.get("hit") is False]
    assert max(cleared) == 50
    assert min(not_cleared) == 51


@pytest.mark.asyncio
async def test_finished_ladder_result_below_lowest_step_keeps_lowest_step():
    """When actual (4) falls below the lowest step (5+), keep the lowest step (5+) plus tenths if standalone, or only 5+ with sibling."""
    # Case 1: standalone 5..60 with actual=4 on a multi-player Kalshi market (teammate cleared a line so the market stays active) -> keeps 5 and [10, 20, 30, 40, 50, 60]
    event1 = _make_nfl_event(
        status="completed",
        box_players={
            "Ja'Marr Chase": {"receiving yards": 4},
            "Tee Higgins": {"receiving yards": 25},
        },
    )
    mkt1 = _make_market(
        id=82001,
        name="New Orleans Saints vs Cincinnati Bengals: Receiving Yards",
        external_id="KXNFLANYRECYDS-26NOV29NOSCIN",
    )
    outs1 = [
        _make_prop_outcome(
            id=6000 + thr,
            market_id=mkt1.id,
            player="Ja'Marr Chase",
            threshold=thr,
            actual=4,
        )
        for thr in range(5, 61)
    ] + [
        _make_prop_outcome(
            id=6500 + thr,
            market_id=mkt1.id,
            player="Tee Higgins",
            threshold=thr,
            actual=25,
        )
        for thr in (20, 30)
    ]
    payload1, _, _ = await events_route._build_game_markets(
        event1.id, _mock_db(event1, [mkt1], outs1), skip_opening_validity=True
    )
    assert _extract_thresholds(payload1, "Ja'Marr Chase") == [5, 10, 20, 30, 40, 50, 60]
    chase_rows1 = [r for r in payload1["player_props"] if "ja'marr chase" in r["outcome_name"].lower()]
    assert chase_rows1 and all(r["hit"] is False for r in chase_rows1)

    # Case 2: with sibling round ladder [20, 40, 60] -> one-step keeps ONLY lowest step 5+
    event2 = _make_nfl_event(
        status="completed",
        box_players={
            "Ja'Marr Chase": {"receiving yards": 4},
            "Tee Higgins": {"receiving yards": 25},
        },
    )
    mkt_round = _make_market(
        id=82002,
        name="New Orleans Saints vs Cincinnati Bengals: Receiving Yards",
        external_id="KXNFLRECYDS-26NOV29NOSCIN",
    )
    mkt_one = _make_market(
        id=82003,
        name="New Orleans Saints vs Cincinnati Bengals: Receiving Yards",
        external_id="KXNFLANYRECYDS-26NOV29NOSCIN",
    )
    outs2 = [
        _make_prop_outcome(
            id=7000 + thr,
            market_id=mkt_round.id,
            player="Ja'Marr Chase",
            threshold=thr,
            actual=4,
        )
        for thr in (20, 40, 60)
    ] + [
        _make_prop_outcome(
            id=7500 + thr,
            market_id=mkt_round.id,
            player="Tee Higgins",
            threshold=thr,
            actual=25,
        )
        for thr in (20, 40)
    ] + [
        _make_prop_outcome(
            id=8000 + thr,
            market_id=mkt_one.id,
            player="Ja'Marr Chase",
            threshold=thr,
            actual=4,
        )
        for thr in range(5, 61)
        if thr not in (20, 40, 60)
    ] + [
        _make_prop_outcome(
            id=8500 + thr,
            market_id=mkt_one.id,
            player="Tee Higgins",
            threshold=thr,
            actual=25,
        )
        for thr in range(5, 61)
        if thr not in (20, 40, 60)
    ]
    payload2, _, _ = await events_route._build_game_markets(
        event2.id, _mock_db(event2, [mkt_round, mkt_one], outs2), skip_opening_validity=True
    )
    assert _extract_thresholds(payload2, "Ja'Marr Chase", source_market_id=mkt_one.id) == [5]
    assert _extract_thresholds(payload2, "Ja'Marr Chase", source_market_id=mkt_round.id) == [20, 40, 60]
    chase_rows2 = [r for r in payload2["player_props"] if "ja'marr chase" in r["outcome_name"].lower()]
    assert chase_rows2 and all(r["hit"] is False for r in chase_rows2)


@pytest.mark.asyncio
async def test_finished_ladder_result_above_highest_step_and_short_ladders_and_protected_sibling():
    """Covers result above highest step, short integer ladders left whole, and Protected siblings not suppressing tenth steps."""
    # Result 60 above highest step 1..50, plus short Receptions 1..12 ladder, plus Protected sibling
    event = _make_nfl_event(
        status="completed",
        box_players={
            "Chris Olave": {"receiving yards": 60, "receptions": 7},
        },
    )
    mkt_rec_yds = _make_market(
        id=83001,
        name="New Orleans Saints vs Cincinnati Bengals: Receiving Yards",
        external_id="KXNFLANYRECYDS-26NOV29NOSCIN",
    )
    mkt_prot = _make_market(
        id=83002,
        name="New Orleans Saints vs Cincinnati Bengals: Receiving Yards",
        external_id="KXNFLRECYDSPROT-26NOV29NOSCIN",
    )
    mkt_receptions = _make_market(
        id=83003,
        name="New Orleans Saints vs Cincinnati Bengals: Receptions",
        external_id="KXNFLREC-26NOV29NOSCIN",
    )
    outs = (
        [
            _make_prop_outcome(
                id=9000 + thr,
                market_id=mkt_rec_yds.id,
                player="Chris Olave",
                threshold=thr,
                actual=60,
            )
            for thr in range(1, 51)
        ]
        + [
            _make_prop_outcome(
                id=9500 + thr,
                market_id=mkt_prot.id,
                player="Chris Olave",
                threshold=thr,
                actual=60,
            )
            for thr in (25, 50, 75)
        ]
        + [
            _make_prop_outcome(
                id=9700 + thr,
                market_id=mkt_receptions.id,
                player="Chris Olave",
                threshold=thr,
                actual=7,
            )
            for thr in range(1, 13)
        ]
    )
    payload, _, _ = await events_route._build_game_markets(
        event.id, _mock_db(event, [mkt_rec_yds, mkt_prot, mkt_receptions], outs), skip_opening_validity=True
    )
    # Protected sibling must not suppress every 10th step on standard 1-step ladder.
    rec_yds_thrs = [
        int(r["threshold"])
        for r in payload["player_props"]
        if r.get("_market_id") == mkt_rec_yds.id
    ]
    assert sorted(rec_yds_thrs) == [10, 20, 30, 40, 50]
    # Short 12-step Receptions ladder stays whole.
    rec_thrs = [
        int(r["threshold"])
        for r in payload["player_props"]
        if r.get("_market_id") == mkt_receptions.id
    ]
    assert sorted(rec_thrs) == list(range(1, 13))


@pytest.mark.asyncio
async def test_finished_ladder_unknown_result_fails_open_and_venue_settlement_fallback_works():
    """Ungraded ladder with no box score keeps all rungs; clean monotone venue settlement thins even without box score."""
    event_ungraded = _make_nfl_event(status="completed", box_players=None)
    mkt1 = _make_market(
        id=84001,
        name="New Orleans Saints vs Cincinnati Bengals: Rushing Yards",
        external_id="KXNFLANYRSHYDS-26NOV29NOSCIN",
        status="open",
    )
    outs_ungraded = [
        _make_prop_outcome(
            id=11000 + thr,
            market_id=mkt1.id,
            player="Chase Brown",
            threshold=thr,
            actual=None,
            settled=False,
            live_prob=max(0.10, min(0.90, 0.90 - 0.02 * (thr - 1))),
        )
        for thr in range(1, 31)
    ]
    payload_ungraded, _, _ = await events_route._build_game_markets(
        event_ungraded.id, _mock_db(event_ungraded, [mkt1], outs_ungraded), skip_opening_validity=True
    )
    assert _extract_thresholds(payload_ungraded, "Chase Brown") == list(range(1, 31))

    # Path B: no box score, but clean monotone api_settlement around 18/19.
    event_venue = _make_nfl_event(status="completed", box_players=None)
    mkt2 = _make_market(
        id=84002,
        name="New Orleans Saints vs Cincinnati Bengals: Rushing Yards",
        external_id="KXNFLANYRSHYDS-26NOV29NOSCIN",
    )
    outs_venue = [
        _make_prop_outcome(
            id=12000 + thr,
            market_id=mkt2.id,
            player="Chase Brown",
            threshold=thr,
            actual=18,
            settled=True,
        )
        for thr in range(1, 35)
    ]
    payload_venue, _, _ = await events_route._build_game_markets(
        event_venue.id, _mock_db(event_venue, [mkt2], outs_venue), skip_opening_validity=True
    )
    assert _extract_thresholds(payload_venue, "Chase Brown") == [10, 18, 19, 20, 30]


@pytest.mark.asyncio
async def test_live_and_upcoming_games_remain_byte_for_byte_unchanged():
    """Live and upcoming games never thin one-step ladders and produce identical responses with thinning wired."""
    for status in ("in_progress", "scheduled"):
        event = _make_nfl_event(status=status)
        sibling_thrs = [25, 50]
        mkt_round = _make_market(
            id=85001,
            name="New Orleans Saints vs Cincinnati Bengals: Receiving Yards",
            external_id="KXNFLRECYDS-26NOV29NOSCIN",
            status="open",
        )
        mkt_one = _make_market(
            id=85002,
            name="New Orleans Saints vs Cincinnati Bengals: Receiving Yards",
            external_id="KXNFLANYRECYDS-26NOV29NOSCIN",
            status="open",
        )
        outcomes = [
            _make_prop_outcome(
                id=13000 + thr,
                market_id=mkt_round.id,
                player="Chris Olave",
                threshold=thr,
                settled=False,
                prob_override=round(max(0.06, min(0.94, 0.90 - 0.01 * thr)), 4),
            )
            for thr in sibling_thrs
        ] + [
            _make_prop_outcome(
                id=14000 + thr,
                market_id=mkt_one.id,
                player="Chris Olave",
                threshold=thr,
                settled=False,
                prob_override=round(max(0.06, min(0.94, 0.92 - 0.01 * thr)), 4),
            )
            for thr in range(1, 61)
            if thr not in set(sibling_thrs)
        ]

        baseline_thinner_called = 0

        def _fail_if_called(*args, **kwargs):
            nonlocal baseline_thinner_called
            baseline_thinner_called += 1
            return {}

        from app.utils import finished_ladder_thinning as flt

        with (
            patch.object(flt, "thin_finished_one_step_prop_outcomes", side_effect=_fail_if_called),
            patch("app.routes.events.load_unsupported_opening_ids", new=AsyncMock(return_value=set())),
        ):
            payload, _, _ = await events_route._build_game_markets(
                event.id,
                _mock_db(event, [mkt_round, mkt_one], outcomes),
                skip_opening_validity=True,
            )

        assert baseline_thinner_called == 0
        assert _extract_thresholds(payload, "Chris Olave") == list(range(1, 61))
        assert len(payload["player_props"]) == 60


def test_magicmock_markets_and_outcomes_are_safely_ignored():
    """Unset MagicMock attributes on test fixtures must never raise TypeError during thinning."""
    from unittest.mock import MagicMock

    from app.utils.finished_ladder_thinning import thin_finished_one_step_prop_outcomes

    mock_market = MagicMock(id=99901)
    mock_outcome = MagicMock(id=99902, market_id=99901)
    out = thin_finished_one_step_prop_outcomes(
        [mock_market],
        {99901: [mock_outcome]},
        classify_market=events_route._classify_game_market,
        is_team_stat_market=events_route._is_team_stat_market,
        is_team_stat_line=events_route._is_team_stat_line,
        player_prop_re=events_route._PLAYER_PROP_RE,
        player_outcome_re=events_route._PLAYER_OUTCOME_RE,
        is_scoring_race_market=events_route._is_scoring_race_market,
        is_kalshi_game_winner_series=events_route._is_kalshi_game_winner_series,
        is_extra_innings_market=events_route._is_extra_innings_market,
        leg_names_its_own_subject=events_route._leg_names_its_own_subject,
        placeholder_team_re=events_route._PLACEHOLDER_TEAM_RE,
        extract_threshold=events_route._extract_threshold,
        prop_player_and_stat=events_route._prop_player_and_stat,
        prop_side=events_route._prop_side,
        resolve_actual=lambda _m, _o: None,
        authority_tier=events_route.authority_tier,
        is_protected_market=lambda _m: False,
        is_empty_book_midpoint=events_route.is_empty_book_midpoint,
        leg_price_refuted_by_its_book=events_route._leg_price_refuted_by_its_book,
        has_no_real_price=events_route.has_no_real_price,
    )
    assert out == {99901: [mock_outcome]}


@pytest.mark.asyncio
async def test_finished_ladder_eighty_percent_one_step_ratio_boundary():
    """Hold the 80% one-step density threshold on both sides (just under stays whole, >=80% thins)."""
    from app.utils.finished_ladder_thinning import is_one_step_ladder

    # 20 thresholds -> 19 gaps: 15 one-step gaps (0.7895 < 0.80) stays whole.
    under_80 = [10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 30, 35, 40, 45]
    # 21 thresholds -> 20 gaps: 16 one-step gaps (0.8000 >= 0.80) is thinned.
    at_80 = [10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 30, 35, 40, 45]

    assert is_one_step_ladder(under_80) is False
    assert is_one_step_ladder(at_80) is True

    event = _make_nfl_event(
        status="completed",
        box_players={
            "Chris Olave": {"receiving yards": 22},
            "Chase Brown": {"rushing yards": 22},
        },
    )
    mkt_under = _make_market(
        id=86001,
        name="New Orleans Saints vs Cincinnati Bengals: Receiving Yards",
        external_id="KXNFLANYRECYDS-26NOV29NOSCIN",
    )
    mkt_over = _make_market(
        id=86002,
        name="New Orleans Saints vs Cincinnati Bengals: Rushing Yards",
        external_id="KXNFLANYRSHYDS-26NOV29NOSCIN",
    )
    outcomes = [
        _make_prop_outcome(
            id=15000 + idx,
            market_id=mkt_under.id,
            player="Chris Olave",
            threshold=thr,
            actual=22,
        )
        for idx, thr in enumerate(under_80)
    ] + [
        _make_prop_outcome(
            id=16000 + idx,
            market_id=mkt_over.id,
            player="Chase Brown",
            threshold=thr,
            actual=22,
        )
        for idx, thr in enumerate(at_80)
    ]

    payload, _, _ = await events_route._build_game_markets(
        event.id,
        _mock_db(event, [mkt_under, mkt_over], outcomes),
        skip_opening_validity=True,
    )
    assert _extract_thresholds(payload, "Chris Olave", source_market_id=mkt_under.id) == under_80
    assert _extract_thresholds(payload, "Chase Brown", source_market_id=mkt_over.id) == [
        10,
        20,
        22,
        23,
        30,
        40,
    ]


@pytest.mark.asyncio
async def test_finished_game_total_and_spread_ladders_remain_whole():
    """Finished games keep game-total and spread integer ladders whole while thinning player props."""
    event = _make_nfl_event(
        status="completed",
        box_players={"Chase Brown": {"rushing yards": 17}},
    )
    # _make_nfl_event sets home_score=19, away_score=9 -> total=28, home margin=10.
    mkt_total = _make_market(
        id=87001,
        name="New Orleans Saints at Cincinnati Bengals: Total Points",
        external_id="KXNFLTOTAL-26NOV29NOSCIN",
        status="resolved",
    )
    mkt_spread = _make_market(
        id=87002,
        name="New Orleans Saints at Cincinnati Bengals: Spread",
        external_id="KXNFLSPREAD-26NOV29NOSCIN",
        status="resolved",
    )
    mkt_prop = _make_market(
        id=87003,
        name="New Orleans Saints vs Cincinnati Bengals: Rushing Yards",
        external_id="KXNFLANYRSHYDS-26NOV29NOSCIN",
    )

    total_thrs = list(range(20, 40))  # 20 consecutive 1-step integers
    spread_thrs = list(range(1, 21))  # 20 consecutive 1-step integers

    ts = datetime.now(UTC) - timedelta(minutes=10)
    total_outcomes = [
        SimpleNamespace(
            id=17000 + thr,
            market_id=mkt_total.id,
            name=f"Over {thr}",
            team_id=None,
            current_probability=1.0 if 28 > thr else 0.0,
            current_american_odds=None,
            current_yes_bid=1.0 if 28 > thr else 0.0,
            current_yes_ask=1.0 if 28 > thr else 0.0,
            opening_probability=0.5,
            opening_american_odds=None,
            opening_captured_at=None,
            calibration_probability=None,
            probability_change_24h=None,
            rank=None,
            rank_change_24h=None,
            opening_source=None,
            is_winner=(28 > thr),
            resolution_source="api_settlement",
            external_id=f"tot-{thr}",
            volume=500.0,
            last_updated=ts,
            price_changed_at=ts,
            volume_24h=250.0,
            volume_24h_at=ts,
        )
        for thr in total_thrs
    ]
    spread_outcomes = [
        SimpleNamespace(
            id=18000 + thr,
            market_id=mkt_spread.id,
            name=f"Cincinnati Bengals wins by over {thr} Points",
            team_id=None,
            current_probability=1.0 if 10 > thr else 0.0,
            current_american_odds=None,
            current_yes_bid=1.0 if 10 > thr else 0.0,
            current_yes_ask=1.0 if 10 > thr else 0.0,
            opening_probability=0.5,
            opening_american_odds=None,
            opening_captured_at=None,
            calibration_probability=None,
            probability_change_24h=None,
            rank=None,
            rank_change_24h=None,
            opening_source=None,
            is_winner=(10 > thr),
            resolution_source="api_settlement",
            external_id=f"spr-{thr}",
            volume=500.0,
            last_updated=ts,
            price_changed_at=ts,
            volume_24h=250.0,
            volume_24h_at=ts,
        )
        for thr in spread_thrs
    ]
    prop_outcomes = [
        _make_prop_outcome(
            id=19000 + thr,
            market_id=mkt_prop.id,
            player="Chase Brown",
            threshold=thr,
            actual=17,
        )
        for thr in range(1, 31)
    ]

    payload, _, _ = await events_route._build_game_markets(
        event.id,
        _mock_db(event, [mkt_total, mkt_spread, mkt_prop], total_outcomes + spread_outcomes + prop_outcomes),
        skip_opening_validity=True,
    )
    served_totals = sorted(
        int(r["threshold"]) for r in payload["totals"] if r.get("_market_id") == mkt_total.id
    )
    served_spreads = sorted(
        int(abs(r["threshold"])) for r in payload["spreads"] if r.get("_market_id") == mkt_spread.id
    )
    assert served_totals == total_thrs
    assert served_spreads == spread_thrs
    assert _extract_thresholds(payload, "Chase Brown", source_market_id=mkt_prop.id) == [
        10,
        17,
        18,
        20,
        30,
    ]

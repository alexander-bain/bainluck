"""Nightly grouping exams with fictional players, teams, and prices."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from app.tasks import celery_app, container_week_leaders, grouping_exam_prepare as prep
from app.tasks.container_proposer import (
    CONTAINER_PREVIEWS_DECK_KEY_PREFIX,
    CONTAINER_PREVIEWS_REDIS_KEY,
    CONTAINER_PREVIEWS_TTL_SECONDS,
)
from app.utils import field_band, subject_sequence
from app.utils.container_nfl_leaders import WeekGameProps
from app.utils.grouping_exam import (
    EXAM_CARD_LIMIT,
    REPLAY_COUNT,
    ExamCard,
    freeze_exam_cards,
    freeze_week_leader_cases,
)
from app.utils.grouping_licence_registry import load_grouping_licences
from app.utils.roundup_containers import load_roundup_definitions_from_dir
from app.utils.task_verdict import (
    FAILED,
    PARTIAL,
    TaskFailedVerdictError,
    raise_if_failed_verdict,
    verdict_for,
)

# All exam and snapshot times in these fixtures use this fixed clock.
NOW = datetime(2024, 12, 4, 12, tzinfo=timezone.utc)
TEAM = "Port City 88ers"
OTHER_TEAM = "Lake Bluff Pines"
PLAYER = "Mara Quill"


class PreviewStore(dict):
    def set(self, key, payload, *, ex):
        assert ex == CONTAINER_PREVIEWS_TTL_SECONDS
        self[key] = json.loads(payload)
        return True


def _registry(**statuses):
    return {"kinds": {kind: {"status": status} for kind, status in statuses.items()}}


def _pair(key):
    return {
        "id": key,
        "proposed_card": {"title": TEAM},
        "best_single": {"name": PLAYER, "yes_probability": 0.51},
        "reproduces": True,
    }


def test_every_current_held_kind_has_a_path_to_its_selector():
    registry = load_grouping_licences()
    held = {kind for kind, row in registry["kinds"].items() if row["status"] == "HELD"}
    assert held == prep.ROUNDUP_KINDS | {"week_prop_leaders"}
    for kind in prep.ROUNDUP_KINDS:
        assert load_roundup_definitions_from_dir(producer_kind=kind)


def test_schedule_uses_the_proposers_background_queue_and_has_limits():
    schedule = celery_app.conf.beat_schedule
    nightly = schedule["prepare-grouping-exams-nightly"]
    assert (
        nightly["options"]["queue"]
        == schedule["propose-uncovered-containers-nightly"]["options"]["queue"]
    )
    task = celery_app.tasks[nightly["task"]]
    assert prep.KIND_BUDGET_S < prep.JOB_BUDGET_S
    assert (
        prep.JOB_BUDGET_S + prep.CACHE_BUDGET_S < task.soft_time_limit < task.time_limit
    )
    assert nightly["schedule"].hour == {9}
    assert nightly["schedule"].minute == {46}


def test_frozen_pair_records_order_drift_and_keeps_the_first_numbers():
    baseline = ExamCard("port-city", ("a", "b"), {"title": TEAM}, {"name": PLAYER})
    reordered = ExamCard("port-city", ("b", "a"), {}, {})
    [frozen] = freeze_exam_cards([[baseline], [reordered], [baseline]])
    assert frozen["proposed_card"] == {"title": TEAM}
    assert frozen["best_single"] == {"name": PLAYER}
    assert frozen["members"] == ["a", "b"]
    assert not frozen["reproduces"]
    baseline.card["title"] = OTHER_TEAM
    assert frozen["proposed_card"]["title"] == TEAM
    assert not freeze_exam_cards([[baseline], [], [baseline]])[0]["reproduces"]


async def test_reads_only_held_kinds_caps_cards_and_keeps_two_private_preview_addresses():
    store = PreviewStore({CONTAINER_PREVIEWS_REDIS_KEY: "proposer preview"})
    selected = list(range(EXAM_CARD_LIMIT + 5))
    attempted = []

    async def read_cases(kind, now, client):
        assert now == NOW and client is store
        for item in selected:
            attempted.append(kind)
            yield [_pair(f"port-city-{item}")], (
                ("eligible_field_thin",) if item == 1 else ()
            )

    summary = await prep.run_grouping_exam_preparation(
        redis_client=store,
        as_of=NOW,
        registry=_registry(
            field_band="HELD", sibling_family="PASS", same_deadline_board="FAIL"
        ),
        read_cases=read_cases,
    )
    assert summary["terminal"] == "complete"
    assert attempted == ["field_band"] * EXAM_CARD_LIMIT
    assert summary["kinds"]["field_band"] == {
        "cards_made": EXAM_CARD_LIMIT,
        "terminal": "complete",
        "rule_failures": {"eligible_field_thin": 1},
        "reproduced": EXAM_CARD_LIMIT,
        "reproduce_rate": 1.0,
        "deferred": False,
    }
    assert store[CONTAINER_PREVIEWS_REDIS_KEY] == "proposer preview"
    latest = store[CONTAINER_PREVIEWS_DECK_KEY_PREFIX + prep.EXAM_PREVIEW_LATEST]
    assert latest == store[CONTAINER_PREVIEWS_DECK_KEY_PREFIX + summary["deck_id"]]
    assert len(latest["pages"]) == EXAM_CARD_LIMIT
    assert all(page["state"] == "preview" for page in latest["pages"])
    assert latest["ranked_audit"][0]["kind"] == "field_band"


async def test_zero_cards_is_partial_even_when_another_kind_finishes(caplog):
    async def read_cases(kind, now, client):
        if kind == "subject_sequence":
            yield [], ("sequence.unpriced_game_n",)
        else:
            yield [_pair("port-city")], ()

    with caplog.at_level(logging.INFO, logger=prep.__name__):
        summary = await prep.run_grouping_exam_preparation(
            redis_client=PreviewStore(),
            as_of=NOW,
            registry=_registry(field_band="HELD", subject_sequence="HELD"),
            read_cases=read_cases,
        )
    assert raise_if_failed_verdict(prep.TASK_NAME, summary).verdict == PARTIAL
    assert summary["cards_made"] == 1
    assert summary["kinds"]["subject_sequence"]["reproduce_rate"] is None
    assert summary["kinds"]["subject_sequence"]["terminal"] == "partial"
    assert "subject_sequence produced no cards: sequence.unpriced_game_n" in caplog.text
    assert "Grouping exam preparation terminal=partial" in caplog.text


@pytest.mark.parametrize("reason", ["week_not_published", "unsupported_selector", None])
async def test_a_held_kind_without_candidates_is_partial(reason):
    async def read_cases(kind, now, client):
        if reason is not None:
            yield [], (reason,)

    store = PreviewStore()
    summary = await prep.run_grouping_exam_preparation(
        redis_client=store,
        as_of=NOW,
        registry=_registry(week_prop_leaders="HELD"),
        read_cases=read_cases,
    )
    assert summary["terminal"] == "partial"
    assert summary["errors"] == []
    assert raise_if_failed_verdict(prep.TASK_NAME, summary).verdict == PARTIAL
    [kind] = summary["kinds"].values()
    assert kind["terminal"] == "partial"
    assert kind["rule_failures"] == {reason or "no_cards": 1}
    deck = store[CONTAINER_PREVIEWS_DECK_KEY_PREFIX + prep.EXAM_PREVIEW_LATEST]
    assert deck["ranked_audit"] == [{"kind": "week_prop_leaders", **kind}]


@pytest.mark.parametrize(
    "fault",
    [RuntimeError, TimeoutError, "selector_case_failed", "unstable_members"],
)
async def test_an_empty_kind_with_a_failed_selector_or_case_raises(fault):
    async def read_cases(kind, now, client):
        if isinstance(fault, type):
            raise fault("The fixture selector failed")
        yield [], (fault,)

    summary = await prep.run_grouping_exam_preparation(
        redis_client=PreviewStore(),
        as_of=NOW,
        registry=_registry(week_prop_leaders="HELD"),
        read_cases=read_cases,
    )
    assert summary["terminal"] == "failed"
    assert summary["kinds"]["week_prop_leaders"]["terminal"] == "failed"
    with pytest.raises(TaskFailedVerdictError, match="week_prop_leaders"):
        raise_if_failed_verdict(prep.TASK_NAME, summary)


async def test_kind_budget_keeps_completed_pairs_and_closes_the_selector():
    closed = False

    async def read_cases(kind, now, client):
        nonlocal closed
        try:
            yield [_pair("port-city")], ()
            await asyncio.Event().wait()
        finally:
            closed = True

    summary = await prep.run_grouping_exam_preparation(
        redis_client=PreviewStore(),
        as_of=NOW,
        registry=_registry(field_band="HELD"),
        read_cases=read_cases,
        kind_budget_s=0.02,
    )
    assert closed
    assert summary["cards_made"] == 1
    assert summary["deferred"] == ["field_band"]
    assert summary["kinds"]["field_band"]["rule_failures"] == {
        "kind_budget_exhausted": 1
    }
    assert verdict_for(prep.TASK_NAME, summary).verdict == PARTIAL


async def test_a_deferred_kind_waits_for_the_next_pass_without_a_read():
    async def read_cases(kind, now, client):
        pytest.fail("The whole-job time budget was exhausted")
        yield [], ()

    summary = await prep.run_grouping_exam_preparation(
        redis_client=PreviewStore(),
        as_of=NOW,
        registry=_registry(field_band="HELD"),
        read_cases=read_cases,
        job_budget_s=0,
    )
    assert summary["deferred"] == ["field_band"]
    assert summary["kinds"]["field_band"]["rule_failures"] == {
        "job_budget_exhausted": 1
    }
    assert verdict_for(prep.TASK_NAME, summary).verdict == PARTIAL


async def test_failed_preview_write_cannot_report_green():
    class RefusingStore(PreviewStore):
        def set(self, key, payload, *, ex):
            return False

    async def read_cases(kind, now, client):
        yield [_pair("port-city")], ()

    summary = await prep.run_grouping_exam_preparation(
        redis_client=RefusingStore(),
        as_of=NOW,
        registry=_registry(field_band="HELD"),
        read_cases=read_cases,
    )
    assert summary["deck_id"] is None
    assert summary["errors"] == ["preview_write_failed"]
    assert verdict_for(prep.TASK_NAME, summary).verdict == FAILED


async def test_subject_sequence_replays_the_same_loaded_games(monkeypatch):
    definition = {
        "slug": "port-city-next-games",
        "name": TEAM,
        "category": "nba",
        "rule": {
            "producer": "subject_sequence",
            "sport": "basketball_nba",
            "team_name": TEAM,
            "team_slug": "port-city-88ers",
            "count": 3,
        },
    }
    games = [
        {
            "id": i,
            "sport": "basketball_nba",
            "status": "scheduled",
            "commence_time": NOW + timedelta(days=i),
            "home_team": TEAM,
            "away_team": opponent,
            "hero_probability_source": "blend",
            "hero_probability": p,
            "hero_probability_away": 1 - p,
            "hero_probability_observed_at": NOW - timedelta(minutes=2),
        }
        for i, (p, opponent) in enumerate(
            [(0.6, OTHER_TEAM), (0.49, "Cedar Bay Bays"), (0.73, "Moorlight Kites")],
            start=1,
        )
    ]
    load = AsyncMock(return_value=games)
    monkeypatch.setattr(subject_sequence, "_load_team_events_from_db", load)

    runs = await prep._roundup_runs("subject_sequence", definition, object(), NOW)
    load.assert_awaited_once()
    evaluated = [prep._roundup_card(definition, selected) for selected in runs]
    assert all(card is not None and not faults for card, faults in evaluated)
    [frozen] = freeze_exam_cards([[card] for card, _ in evaluated])
    assert frozen["reproduces"]
    assert frozen["best_single"]["event_id"] == 2
    assert frozen["best_single"]["yes_probability"] == 0.49
    assert [row["event_id"] for row in frozen["proposed_card"]["rows"]] == [1, 2, 3]


async def test_field_band_preserves_the_price_screen_on_all_three_replays(monkeypatch):
    definition = {
        "slug": "port-city-field",
        "name": "Port City cup field",
        "category": "sports",
        "rule": {
            "producer": "field_band",
            "field": "kalshi:201",
            "band": [0.20, 0.80],
            "card_rows": 2,
            "min_field_outcomes": 3,
            "min_band_outcomes": 2,
        },
    }
    field = {
        "id": 201,
        "source": "kalshi",
        "status": "open",
        "mutually_exclusive": False,
        "outcomes": [
            {"id": 1, "name": TEAM, "probability": 0.6},
            {"id": 2, "name": OTHER_TEAM, "probability": 0.49},
            {"id": 3, "name": "Cedar Bay Bays", "probability": 0.37},
        ],
    }
    loader = AsyncMock(return_value=({201: field}, {}))
    monkeypatch.setattr(field_band, "_load_markets_from_db", loader)
    good = await prep._roundup_runs("field_band", definition, object(), NOW)
    assert loader.await_count == 1
    assert len(good) == REPLAY_COUNT
    first, faults = prep._roundup_card(definition, good[0])
    assert not faults
    assert first.single["market_id"] == 201 and first.single["outcome_id"] == 2

    # A withheld outcome is not revived by copying the input or replaying it.
    loader.return_value = ({201: field}, {201: {2}})
    withheld = await prep._roundup_runs("field_band", definition, object(), NOW)
    assert loader.await_count == 2
    assert [prep._refusal_rules(result) for result in withheld] == [
        ("field.spine_withheld_price_n",)
    ] * REPLAY_COUNT


def test_week_cases_replay_the_served_prices_and_refuse_stale_inputs():
    observed = (NOW - timedelta(minutes=2)).isoformat()
    games = {}
    for event_id, player in enumerate((PLAYER, "Kit Arden", "Iona Vale"), start=1):
        kickoff = NOW + timedelta(hours=event_id)
        games[event_id] = WeekGameProps(
            kickoff=kickoff,
            linked_market_ids={event_id * 10},
            valid_until=(NOW + timedelta(seconds=45)).timestamp(),
            body={
                "event_id": event_id,
                "status": "scheduled",
                "home_team": TEAM,
                "away_team": OTHER_TEAM,
                "player_props": [
                    {
                        "_market_id": event_id * 10,
                        "player": {"name": player, "key": f"p-{event_id}"},
                        "player_team": "home",
                        "stat": {"key": "passing_touchdowns"},
                        "line": {"kind": "count_at_least", "value": 3},
                        "side": "over",
                        "period": "full_game",
                        "source_mark": {"state": "single"},
                        "observed_at": observed,
                        "over_probability": 0.7431 - 0.1 * (event_id - 1),
                    }
                ],
            },
        )
    _, [frozen] = freeze_week_leader_cases(
        "nfl-2024-week-14", set(games), games, now=NOW.timestamp()
    )
    assert frozen["reproduces"]
    assert frozen["best_single"]["probability"] == 0.7431
    for game in games.values():
        game.body["player_props"][0]["observed_at"] = (
            NOW - timedelta(days=10)
        ).isoformat()
    _, cards = freeze_week_leader_cases(
        "nfl-2024-week-14", set(games), games, now=NOW.timestamp()
    )
    assert cards == []


async def test_nightly_week_inputs_never_rebuild_a_missing_game_response(monkeypatch):
    fixture = (14, NOW + timedelta(hours=3), "scheduled")
    monkeypatch.setattr(
        container_week_leaders,
        "_load_week_links",
        AsyncMock(return_value=([fixture], {14: {140}})),
    )
    primary = AsyncMock(return_value=None)
    rebuild = AsyncMock(
        side_effect=AssertionError("The exam must only read saved replies")
    )
    monkeypatch.setattr(container_week_leaders, "_read_cached_game_markets", primary)
    monkeypatch.setattr(container_week_leaders, "_read_game_markets", rebuild)

    result = await container_week_leaders.load_week_game_props(
        {14}, object(), budget_s=1, session=object(), cache_as_of=NOW
    )
    assert result == {}
    primary.assert_awaited_once()
    rebuild.assert_not_awaited()

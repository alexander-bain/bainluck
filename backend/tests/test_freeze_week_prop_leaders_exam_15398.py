"""Freeze only gradeable week leader cards from synthetic retained replies."""

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from scripts.freeze_week_prop_leaders_exam import freeze_exam, main, membership_request

_RUNGS = (
    ("passing_touchdowns", 3),
    ("rushing_yards", 100),
    ("receiving_yards", 100),
    ("touchdowns", 1),
)
_PLAYERS = ("Mara Quill", "Orin Vale", "Nia Shore", "Kit Arden")
_PROBABILITIES = (0.7461, 0.7498, 0.365, 0.251)


def _capture(week: int) -> tuple[dict, dict]:
    as_of = datetime(2026, 9, 5, 17, tzinfo=timezone.utc) + timedelta(weeks=week)
    games = []
    links = []
    for slot, (player, probability) in enumerate(
        zip(_PLAYERS, _PROBABILITIES, strict=True), start=1
    ):
        event_id = week * 100 + slot
        player_props = []
        for index, (stat, rung) in enumerate(_RUNGS, start=1):
            market_id = event_id * 10 + index
            player_props.append(
                {
                    "_market_id": market_id,
                    "player": {"name": player, "key": player.lower().replace(" ", "-")},
                    "player_team": "home",
                    "stat": {"key": stat},
                    "line": {"kind": "count_at_least", "value": rung},
                    "side": "over",
                    "period": "full_game",
                    "source_mark": {"state": "single"},
                    "observed_at": (as_of - timedelta(minutes=2)).isoformat(),
                    "over_probability": probability,
                }
            )
            links.append({"event_id": event_id, "market_id": market_id})
        games.append(
            {
                "event_id": event_id,
                "kickoff": (as_of + timedelta(hours=slot)).isoformat(),
                "recorded_at": as_of.isoformat(),
                "valid_until": (as_of + timedelta(seconds=45)).isoformat(),
                "body": {
                    "event_id": event_id,
                    "status": "scheduled",
                    "home_team": "Port City 88ers",
                    "away_team": "Juniper Bay Foxes",
                    "player_props": player_props,
                },
            }
        )
    receipt = {
        "capture_id": f"capture-{week}",
        "week_slug": f"nfl-2026-week-{week}",
        "revision": 4,
        "game_ids": [game["event_id"] for game in games],
    }
    return {**receipt, "as_of": as_of.isoformat(), "games": games}, {
        **receipt,
        "links": links,
    }


def _slate(weeks: int = 5) -> tuple[dict, list]:
    captures, receipts = zip(*(_capture(week) for week in range(1, weeks + 1)))
    return {
        "schema": "week-prop-leaders-captures/1",
        "tuning_card_ids": [],
        "captures": list(captures),
    }, list(receipts)


def test_request_carries_only_captured_rung_ids_and_the_published_revision():
    archive, receipts = _slate(1)
    props = archive["captures"][0]["games"][0]["body"]["player_props"]
    props.append(
        {
            **props[0],
            "_market_id": 99999,
            "line": {"kind": "count_at_least", "value": 2},
        }
    )
    [request] = membership_request(archive)
    assert request == {
        "capture_id": "capture-1",
        "week_slug": "nfl-2026-week-1",
        "revision": 4,
        "market_ids": [link["market_id"] for link in receipts[0]["links"]],
    }


def test_request_refuses_to_truncate_a_large_capture_or_read():
    archive, _ = _slate(21)
    with pytest.raises(ValueError, match="1–20 captures"):
        membership_request(archive)
    archive, _ = _slate(1)
    props = archive["captures"][0]["games"][0]["body"]["player_props"]
    props.extend({**props[0], "_market_id": 10_000 + i} for i in range(513))
    with pytest.raises(ValueError, match="exceeds the exam membership read bound"):
        membership_request(archive)


def test_freeze_preserves_exact_probabilities_and_the_tie_order_at_capture_time():
    archive, receipts = _slate()
    exam = freeze_exam(archive, receipts)
    assert len(exam["cards"]) == len({card["id"] for card in exam["cards"]}) == 20
    assert len(exam["dataset_sha256"]) == 64
    card = exam["cards"][0]
    rows = card["section"]["visual_block"]["items"]
    assert [row["name"] for row in rows] == list(_PLAYERS)
    assert [row["rank"] for row in rows] == [1, 1, 3, 4]
    assert [row["probability"] for row in rows] == list(_PROBABILITIES)
    assert card["single_prop"] == {
        "title": "3 or more touchdown passes",
        "name": "Mara Quill",
        "team": "Port City 88ers",
        "event_id": 101,
        "probability": 0.7461,
        "rendered_percent": 75,
    }
    archive["captures"].reverse()
    receipts.reverse()
    assert freeze_exam(archive, receipts) == exam


def test_tuned_cards_and_a_second_capture_of_one_week_cannot_fill_the_slate():
    archive, receipts = _slate()
    archive["tuning_card_ids"] = ["nfl-2026-week-1/week_passing_touchdowns"]
    duplicate = deepcopy(archive["captures"][0])
    duplicate["capture_id"] = "capture-1-repeat"
    archive["captures"].append(duplicate)
    receipts.append({**receipts[0], "capture_id": duplicate["capture_id"]})
    with pytest.raises(ValueError, match="Only 19 distinct held-out cards qualify"):
        freeze_exam(archive, receipts)


def test_partial_capture_retains_the_complete_week_denominator():
    archive, receipts = _slate()
    missing_game = archive["captures"][0]["games"].pop()["event_id"]
    receipts[0]["links"] = [
        link for link in receipts[0]["links"] if link["event_id"] != missing_game
    ]
    card = freeze_exam(archive, receipts)["cards"][0]
    assert card["game_count"] == 4
    assert card["evaluated_game_count"] == 3
    assert card["unavailable_game_ids"] == [missing_game]


def test_market_links_to_other_games_cannot_rescue_a_short_list():
    archive, receipts = _slate()
    for link in receipts[0]["links"]:
        if link["event_id"] in (101, 102):
            link["event_id"] = 104
    with pytest.raises(ValueError, match="Only 16 distinct held-out cards qualify"):
        freeze_exam(archive, receipts)


def test_stale_game_props_are_not_frozen_as_a_card():
    archive, receipts = _slate()
    for game in archive["captures"][0]["games"]:
        game["body"]["player_props"][0]["observed_at"] = "2026-09-01T12:00:00+00:00"
    with pytest.raises(ValueError, match="Only 19 distinct held-out cards qualify"):
        freeze_exam(archive, receipts)


def test_a_game_reply_recorded_after_the_capture_is_refused():
    archive, _ = _slate()
    capture = archive["captures"][0]
    game = capture["games"][0]
    game["recorded_at"] = (
        datetime.fromisoformat(capture["as_of"]) + timedelta(seconds=1)
    ).isoformat()
    with pytest.raises(ValueError, match="game reply outside its capture time"):
        membership_request(archive)


@pytest.mark.parametrize("change", [{"revision": 5}, {"game_ids": [101, 102, 104]}])
def test_freeze_refuses_membership_from_a_different_published_week(change):
    archive, receipts = _slate()
    receipts[0].update(change)
    with pytest.raises(
        ValueError, match="does not match the published week and revision"
    ):
        freeze_exam(archive, receipts)


def test_freeze_requires_one_receipt_per_capture():
    archive, receipts = _slate()
    with pytest.raises(ValueError, match="exactly one row per retained capture"):
        freeze_exam(archive, receipts[1:])


def test_cli_builds_a_read_request_and_refuses_to_replace_the_frozen_file(
    tmp_path, capsys
):
    archive, receipts = _slate()
    archive_path, receipt_path, output = (
        tmp_path / "archive.json",
        tmp_path / "membership.json",
        tmp_path / "exam.json",
    )
    archive_path.write_text(json.dumps(archive))
    receipt_path.write_text(json.dumps(receipts))

    assert main(["request", str(archive_path)]) == 0
    assert json.loads(capsys.readouterr().out) == membership_request(archive)
    freeze = ["freeze", str(archive_path), str(receipt_path), str(output)]
    assert main(freeze) == 0
    original = output.read_text()
    assert json.loads(original) == freeze_exam(archive, receipts)
    with pytest.raises(SystemExit) as exc:
        main(freeze)
    assert exc.value.code == 2
    assert output.read_text() == original

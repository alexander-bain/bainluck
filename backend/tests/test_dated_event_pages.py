"""Three dated Discover pages. All positive local IDs come from the saved public reads."""

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.utils import container_machinery, machinery_auto_promote
from app.utils.container_machinery import (
    build_container_machinery_producer,
    load_machinery_definition,
    produce_container_machinery,
)
from app.utils.machinery_auto_promote import evaluate_machinery_promotion_gate
from app.utils.roundup_containers import (
    RoundupMembers,
    RoundupRefusal,
    compose_roundup_container,
    compose_roundup_feed_item,
)
from tests.finished_cards import machinery_paths_with_finished


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        if tz is not None:
            return cls.fromtimestamp(NOW.timestamp(), tz=tz)
        return cls(
            NOW.year,
            NOW.month,
            NOW.day,
            NOW.hour,
            NOW.minute,
            NOW.second,
            NOW.microsecond,
        )


NOW = _FrozenDateTime(2026, 12, 9, 19, tzinfo=timezone.utc)
FIXTURE = Path(__file__).with_name("fixtures") / "dated_events_2026_12_09.json"


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    monkeypatch.setattr(container_machinery, "datetime", _FrozenDateTime)
    monkeypatch.setattr(machinery_auto_promote, "datetime", _FrozenDateTime)
    assert container_machinery.datetime.now(timezone.utc) == NOW
    assert machinery_auto_promote.datetime.now(timezone.utc) == NOW


def read_definition(slug):
    paths = {p.stem: p for p in machinery_paths_with_finished()}
    assert slug in paths, f"Missing candidate {slug}"
    return load_machinery_definition(paths[slug])


def inputs():
    saved = json.loads(FIXTURE.read_text())
    return {
        "events": [v["game"] for v in saved["games"].values()],
        "markets": [v["market"] for v in saved["market_reads"].values() if "market" in v],
        "paired_sets": {},
        "market_histories": {},
    }


def market(db, mid):
    return next(row for row in db["markets"] if row["id"] == mid)


def seed_reading(outcome, value, at=NOW):
    outcome.update(probability=value, last_updated=at.isoformat())
    for key in ("rendered_percent", "withheld_reason", "price_withheld"):
        outcome.pop(key, None)


def both_surfaces(definition, result):
    assert isinstance(result, RoundupMembers), result
    producer = build_container_machinery_producer(definition)
    item = compose_roundup_feed_item(producer, result)
    page = compose_roundup_container(producer, result)
    card = item["data"]["roundup"]
    assert card and page
    return card, page


async def test_nba_cup_final_keeps_one_game_and_requires_both_player_awards():
    d = read_definition("machinery-nba-cup-final-2026")
    db = inputs()
    team = market(db, 65536420)
    assert all(o["probability"] is None for o in team["outcomes"])
    assert isinstance(await produce_container_machinery(db, d, now=NOW), RoundupRefusal)

    # Control only. These two real player rows had no public number on Dec 9.
    seed_reading(team["outcomes"][0], 0.71)
    seed_reading(team["outcomes"][1], 0.54)
    built = await produce_container_machinery(db, d, now=NOW)
    card, page = both_surfaces(d, built)
    assert [sec["class"] for sec in built.sections] == ["cup_final", "cup_mvp", "cup_team"]
    assert [[m["id"] for m in sec["members"]] for sec in built.sections] == [
        [15360441], [68948379], [65536420],
    ]
    game = built.sections[0]["visual_block"]["items"][0]
    assert (game["away_team"], game["home_team"]) == ("San Antonio Spurs", "Boston Celtics")
    assert (game["away_pct"], game["home_pct"]) == (57, 43)
    assert card["rows"][0]["event_id"] == 15360441
    assert page["sections"][0]["members"][0]["id"] == 15360441
    # A related Cup title field or the verified MVP with a different shared-award
    # rule cannot replace the scheduled game or the selected award.
    assert {52755817, 59249431, 60629719}.isdisjoint(m["id"] for m in built.members)
    honors = built.sections[2]["visual_block"]
    assert honors["form_id"] == "contender_spotlight"
    assert [o["rendered_percent"] for o in honors["items"][0]["outcomes"]] == [71, 54]
    for row in team["outcomes"][:2]:
        seed_reading(row, 0.4, NOW - timedelta(hours=25))
    assert isinstance(await produce_container_machinery(db, d, now=NOW), RoundupRefusal)


async def test_heisman_keeps_four_finalists_and_combines_the_same_named_outcome():
    d = read_definition("machinery-heisman-2026")
    db = inputs()
    assert isinstance(await produce_container_machinery(db, d, now=NOW), RoundupRefusal)
    trophy = market(db, 189)
    assert not any(o["name"] == "Gio Lopez" for o in trophy["outcomes"])
    # An in-memory test row only. A negative ID is never a public listing.
    missing_finalist = {"id": -1, "name": "Gio Lopez"}
    seed_reading(missing_finalist, 0.03)
    trophy["outcomes"].append(missing_finalist)
    seed_reading(next(o for o in trophy["outcomes"] if o["name"] == "Darian Mensah"), 0.06)
    vote = market(db, 73269437)
    assert vote["outcomes"][0]["probability"] is None
    seed_reading(vote["outcomes"][0], 0.07)
    for mid, value in [(58015867, 0.60), (58290462, 0.40)]:
        seed_reading(next(o for o in market(db, mid)["outcomes"] if o["name"] == "Junior"), value)

    built = await produce_container_machinery(db, d, now=NOW)
    card, page = both_surfaces(d, built)
    assert [sec["class"] for sec in built.sections] == [
        "heisman_winner", "heisman_conference", "heisman_class", "heisman_vote",
    ]
    assert all(len(sec["members"]) == 1 for sec in built.sections)
    lead = built.sections[0]["visual_block"]["items"][0]
    assert {o["name"] for o in lead["outcomes"]} == {
        "Devon Dampier", "Gio Lopez", "Darian Mensah", "Jeremiah Smith",
    }
    assert card["rows"][0]["market_id"] == 189
    assert page["sections"][0]["members"][0]["id"] == 189
    class_rows = built.sections[2]["visual_block"]["items"][0]["outcomes"]
    junior, = (o for o in class_rows if o["name"] == "Junior")
    assert junior["source_mark"]["state"] == "blend"
    assert junior["probability"] == pytest.approx(0.50)
    covered = set(built.covered_market_ids) | {m["id"] for sec in built.sections for m in sec["members"]}
    assert covered == {189, 58420259, 58015867, 58290462, 73269437}
    # A late ceremony can change one conference listing to Other. The board
    # that waits longer cannot supply a second reading for this section.
    assert [m["id"] for m in built.sections[1]["members"]] == [58420259]
    # An old contribution to Junior cannot re-enter the blend through a fresh
    # Senior/Graduate row from the same listing.
    old_junior = next(o for o in market(db, 58015867)["outcomes"] if o["name"] == "Junior")
    seed_reading(old_junior, 0.60, NOW - timedelta(hours=25))
    single = await produce_container_machinery(db, d, now=NOW)
    class_item = single.sections[2]["visual_block"]["items"][0]
    only_junior, = (o for o in class_item["outcomes"] if o["name"] == "Junior")
    assert only_junior["source_mark"]["state"] == "single"
    assert only_junior["probability"] == pytest.approx(0.40)
    # A fresh teammate cannot make an old finalist current. The other winner
    # listing handles shared winners differently and cannot fill that hole.
    seed_reading(missing_finalist, 0.03, NOW - timedelta(hours=25))
    assert isinstance(await produce_container_machinery(db, d, now=NOW), RoundupRefusal)


async def test_cfp_first_round_keeps_all_four_real_games_in_kickoff_order():
    d = read_definition("machinery-cfp-first-round-2026")
    db = inputs()
    db["events"].reverse()
    ids = [15359392, 15359350, 15359351, 15359393]
    built = await produce_container_machinery(db, d, now=NOW)
    card, page = both_surfaces(d, built)
    game_section, = built.sections
    assert [m["id"] for m in game_section["members"]] == ids
    assert [it["event_id"] for it in card["rows"]] == ids[:3]
    assert [m["id"] for m in page["sections"][0]["members"]] == ids
    assert [(it["away_pct"], it["home_pct"]) for it in game_section["visual_block"]["items"]] == [
        (47, 53), (36, 64), (10, 90), (31, 69),
    ]
    by_id = {row["id"]: row for row in db["events"]}
    # A real bowl on the same day, a title field and qualification markets
    # cannot fill a missing first-round game.
    assert 15359544 in by_id and 52755851 in {m["id"] for m in db["markets"]}
    missing = {**db, "events": [ev for ev in db["events"] if ev["id"] != ids[0]]}
    assert isinstance(await produce_container_machinery(missing, d, now=NOW), RoundupRefusal)
    duplicate = {**db, "events": [*db["events"], deepcopy(by_id[ids[0]])]}
    assert isinstance(await produce_container_machinery(duplicate, d, now=NOW), RoundupRefusal)
    # One confirmed score and three open games can share the round.
    final = by_id[ids[0]]
    final.update(
        status="completed", home_score=21, away_score=17, hero_probability_source="settled",
        hero_probability=1.0, hero_probability_away=0.0,
        current_odds={"home_rendered_percent": 100, "away_rendered_percent": 0},
    )
    mixed = await produce_container_machinery(db, d, now=NOW)
    assert isinstance(mixed, RoundupMembers)
    first = mixed.sections[0]["visual_block"]["items"][0]
    assert (first["status"], first["home_score"], first["away_score"]) == ("completed", 21, 17)
    assert first["home_pct"] == 100
    producer = build_container_machinery_producer(d)
    assert evaluate_machinery_promotion_gate(compose_roundup_feed_item(producer, mixed), now=NOW).public
    # The page keeps both scores. Two open games are too few for a Discover card.
    second = by_id[ids[1]]
    second.update(
        status="completed", home_score=17, away_score=21, hero_probability_source="settled",
        hero_probability=0.0, hero_probability_away=1.0,
        current_odds={"home_rendered_percent": 0, "away_rendered_percent": 100},
    )
    late_round = await produce_container_machinery(db, d, now=NOW)
    assert isinstance(late_round, RoundupMembers)
    assert len(compose_roundup_container(producer, late_round)["sections"][0]["members"]) == 4
    decision = evaluate_machinery_promotion_gate(compose_roundup_feed_item(producer, late_round), now=NOW)
    assert not decision.public and decision.reason == "check_1_too_few_trading_members"
    final["hero_probability_source"] = "final_unresolved"
    assert isinstance(await produce_container_machinery(db, d, now=NOW), RoundupRefusal)
    final["hero_probability_source"] = "settled"
    by_id[ids[2]]["hero_probability_observed_at"] = (NOW - timedelta(hours=25)).isoformat()
    assert isinstance(await produce_container_machinery(db, d, now=NOW), RoundupRefusal)

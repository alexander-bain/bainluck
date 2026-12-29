"""Synthetic board aliases, the seven prior PT dates and the stock safety net."""

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.utils import guess_daily as daily
from app.utils import guess_daily_precheck as precheck
from app.utils.guess_story_clusters import story_clusters
from tests.test_guess_daily_stock_rules_16797 import _NOW, _db, _synthetic_day

DAY = _NOW.date()


def _ago(days):
    return (DAY - timedelta(days=days)).isoformat()


@pytest.mark.parametrize("replace", ["medium", "hard"])
def test_board_collision_can_reopen_either_step(replace):
    entry, details, card = _synthetic_day()
    details[6]["name"] = "1999 NBA Finals Winner"
    details[11]["name"] = "NBA Championship 1999"
    with pytest.raises(daily.GuessEditionUnavailableError):
        daily.build_daily_pack(DAY, entry, details, _NOW)

    entry["spares"][replace] = [card(16, "leader" if replace == "medium" else "chance")]
    pack, sources = daily.build_daily_pack(DAY, entry, details, _NOW)
    assert len(pack["cards"]) == 15
    mids = {row["market_id"] for row in sources}
    assert mids & {6, 11} == ({11} if replace == "medium" else {6})
    assert {row["swapped_reason"] for row in sources if row["market_id"] == 16} == {
        "repeated_story_cluster"
    }


def test_a_pair_cools_both_markets_even_when_the_other_card_uses_a_different_outcome():
    entry, details, card = _synthetic_day()
    left = entry["step_cards"]["easy"][0]
    right = entry["step_cards"]["hard"][0]
    left["options"][1]["market_id"] = 11
    details[11]["outcomes"].append(details[1]["outcomes"][1])
    assert left["options"][1]["outcome_name"] != right["source"]["outcome_name"]
    entry["spares"]["hard"] = [card(16, "chance")]
    pack, sources = daily.build_daily_pack(DAY, entry, details, _NOW)
    assert len(pack["cards"]) == 15
    assert [row["card_id"] for row in sources if row["market_id"] == 11] == [left["id"]]


async def test_recent_frozen_sources_and_scheduled_primaries_share_one_metadata_read():
    def edition(offset, mid, status="frozen"):
        return SimpleNamespace(
            day_pt=DAY - timedelta(days=offset),
            pack_json={"cards": [{"id": "s01"}], "status": status},
            source_snapshot=[
                {"card_id": "s01", "market_id": mid},
                {"card_id": "unused", "market_id": 88},
            ],
        )

    schedule = {"days": {
        _ago(7): {
            "step_cards": {"easy": [{"source": {"market_id": 12}}]},
            "spares": {"hard": [{"market_id": 13}]},
        },
        _ago(8): {"step_cards": {"hard": [{"market_id": 14}]}},
        _ago(-1): {"step_cards": {"hard": [{"market_id": 15}]}},
    }}
    db = SimpleNamespace(execute=AsyncMock(return_value=[
        SimpleNamespace(id=7, name="NHL Champion"),
        SimpleNamespace(id=12, name="World Series Winner"),
    ]))
    editions = [edition(n, 20 + n) for n in (-1, 0, 8)]
    editions.extend([edition(1, 1), edition(7, 7), edition(4, 4, "draft")])
    keys = await daily.recent_story_clusters(db, DAY, schedule, editions)
    db.execute.assert_awaited_once()
    assert {k for k in keys if k.startswith("market:")} == {"market:1", "market:7", "market:12"}
    for alias in ("Stanley Cup Winner", "MLB Champion"):
        assert keys & story_clusters({"market_id": 99}, {99: {"name": alias}})


@pytest.mark.parametrize("age", [7, 8])
def test_stock_cooldown_expires_after_the_seventh_prior_day(age, monkeypatch):
    entry, details, card = _synthetic_day()
    alternative = card(16, "chance")
    alternative["topic"] = entry["step_cards"]["hard"][0]["topic"]
    entry["spares"]["hard"].append(alternative)
    # Only the spare and the first hard slot compete for this topic.
    details[90] = {"name": "1999 World Series Winner"}
    details[11]["name"] = "MLB Champion 1999"
    schedule = {"days": {
        _ago(9): entry,
        _ago(age): {"step_cards": {"medium": [{"market_id": 90, "kind": "leader"}]}},
        _ago(1): {},
    }}
    first = daily._template_fingerprint(entry["step_cards"]["hard"][0])
    monkeypatch.setattr(daily, "_deterministic_rank", lambda _, fp: "0" if fp == first else fp)
    bank = daily.synthesize_daily_schedule_day(DAY, schedule, market_details=details)
    assert bank
    ids = {t["source"]["market_id"] for t in bank["step_cards"]["hard"]}
    assert (11 in ids) == (age == 8)
    assert (16 in ids) == (age == 7)


async def test_precheck_and_freeze_keep_all_fifteen_when_every_story_is_recent():
    entry, details, _ = _synthetic_day()
    schedule = {"days": {_ago(1): entry}}
    db = _db(None)
    db.scalar.return_value = None
    check = await precheck.precheck_tomorrow_daily_pack(
        db, now_utc=_NOW, target_day=DAY, schedule=schedule,
        market_details=details, file_issues=False,
    )
    assert check["red"] and check["source"] == "none" and check["fallback_ready"]
    db.commit.assert_not_awaited()
    bank = daily.synthesize_daily_schedule_day(DAY, schedule, market_details=details)
    pack, sources = await daily._build_stock_pack(db, DAY, bank, details, _NOW)
    assert len(pack["cards"]) == 15
    assert len({p["market_id"] for p in sources}) == 15


@pytest.mark.parametrize("same_step", [False, True])
def test_stock_preserves_the_last_two_openings_for_a_thin_step(monkeypatch, same_step):
    entry, details, card = _synthetic_day()
    easy = entry["step_cards"]["easy"]
    if same_step:
        easy[4] = card(5, "versus")
        trap = card(17, "versus")
        trap["options"] = [easy[0]["options"][0], easy[4]["options"][1]]
    else:
        trap = card(17, "side")
        entry["spares"]["hard"].append(card(16, "chance"))
        for mid in (11, 16, 17):
            details[mid]["name"] = "World Series Winner"
    entry["spares"]["easy"].append(trap)
    fp = daily._template_fingerprint(trap)
    monkeypatch.setattr(daily, "_deterministic_rank", lambda _, key: "0" if key == fp else key)
    schedule = {"days": {_ago(9): entry, _ago(1): {}}}

    bank = daily.synthesize_daily_schedule_day(DAY, schedule, market_details=details)
    assert bank
    assert all(not t["id"].endswith(fp) for t in bank["step_cards"]["easy"])
    pack, _ = daily.build_daily_pack(DAY, bank, details, _NOW)
    assert len(pack["cards"]) == 15


@pytest.mark.parametrize("order", ["forward", "reverse", "without_overlap"])
def test_two_disjoint_fresh_pairs_beat_an_overlap_and_a_recent_pair(monkeypatch, order):
    entry, details, card = _synthetic_day()
    singles = entry["step_cards"]["easy"][1:4]

    def pair(left, right):
        template = card(left, "versus")
        template["topic"] = "t1"
        template["options"][1] = card(right, "versus")["options"][1]
        return template

    a, b, recent = pair(16, 17), pair(18, 19), pair(20, 21)
    overlap = dict(a, id="s22", options=[a["options"][0], b["options"][1]])
    entry["step_cards"]["easy"] = [
        *singles, recent, a if order == "without_overlap" else overlap,
    ]
    entry["spares"]["easy"] = {
        "forward": [a, b], "reverse": [b, a], "without_overlap": [b],
    }[order]
    monkeypatch.setattr(daily, "is_live_taste_scoring_enabled", lambda: False)
    monkeypatch.setattr(daily, "_draw_random_games_curve", lambda *_: {})
    repeats = 0
    for offset in range(100):
        day = date(2025, 1, 1) + timedelta(days=offset)
        schedule = {"days": {
            (day - timedelta(days=8)).isoformat(): entry,
            (day - timedelta(days=1)).isoformat(): {},
        }}
        bank = daily.synthesize_daily_schedule_day(
            day, schedule, extra_recent_fps={"market:20"}, market_details=details,
        )
        assert bank
        assert {
            option["market_id"]
            for template in bank["step_cards"]["easy"]
            for option in template.get("options", ())
        } == {16, 17, 18, 19}
        pack, sources = daily.build_daily_pack(day, bank, details, _NOW)
        assert len(pack["cards"]) == 15
        repeats += any(row["market_id"] in {20, 21} for row in sources)
    assert repeats == 0


def test_simulated_stock_days_do_not_cool_unplayed_alternatives(monkeypatch):
    entry, details, card = _synthetic_day()
    first = entry["step_cards"]["hard"][0]
    entry["spares"]["hard"].append(dict(card(16, "chance"), topic=first["topic"]))
    fp = daily._template_fingerprint(first)
    monkeypatch.setattr(daily, "_deterministic_rank", lambda _, key: "0" if key == fp else key)
    bank = daily.synthesize_daily_schedule_day(
        DAY, {"days": {_ago(8): entry}}, market_details=details, extra_recent_fps={"market:11"}
    )
    pack, sources = daily.build_daily_pack(DAY, bank, details, _NOW)
    assert len(pack["cards"]) == 15
    assert {s["market_id"] for s in sources} & {11, 16} == {16}


@pytest.mark.parametrize("loaded", [True, False])
async def test_a_fresh_replacement_beyond_the_first_batch_precedes_a_recent_board(monkeypatch, loaded):
    entry, details, card = _synthetic_day()
    entry["_recent_clusters"] = ["market:11"]
    entry["spares"]["hard"] = [
        dict(card(mid, "chance"), topic=entry["step_cards"]["hard"][0]["topic"])
        for mid in range(16, 23)
    ]
    for mid in range(16, 22):
        details[mid]["status"] = "closed"

    async def load(db, ids):
        return {mid: details[mid] for mid in ids}

    monkeypatch.setattr(daily, "load_site_market_details", load)
    selected = {}
    pack, sources = await daily._build_stock_pack(
        None, DAY, entry, details if loaded else None, _NOW, selected
    )
    assert len(pack["cards"]) == 15
    assert {s["market_id"] for s in sources} & {11, 22} == {22}
    assert selected["hard"][0]["source"]["market_id"] == 22


def test_thin_steps_cannot_both_count_the_same_last_board():
    entry, details, card = _synthetic_day()
    entry["spares"]["medium"].append(card(16, "leader"))
    entry["spares"]["easy"].append(card(17, "side"))
    for mid in (6, 11):
        details[mid]["name"] = "NBA Finals Winner"
    for mid in (16, 17):
        details[mid]["name"] = "World Series Winner"
    bank = daily.synthesize_daily_schedule_day(
        DAY, {"days": {_ago(1): entry}}, market_details=details
    )
    assert bank
    _, sources = daily.build_daily_pack(DAY, bank, details, _NOW)
    assert {row["market_id"] for row in sources} & {6, 11, 16, 17} == {11, 16}

"""An Easy single cannot spend the last market needed for a playable pair."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

from app.utils import guess_daily as daily
from app.utils import guess_daily_precheck as precheck
from app.utils.live_taste_model import (
    LIVE_TASTE_SCORING_ENABLED_ENV,
    score_daily_card_taste,
)
from tests.test_guess_daily_stock_rules_16797 import _synthetic_day


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2040, 1, 12, 8, 5, tzinfo=UTC).astimezone(tz)


def _stock(version):
    entry, details, card = _synthetic_day()
    singles = {}
    for n, subject in enumerate(
        ("Apple", "Nvidia", "a town", "a runner", "a pilot", "a sailor"), 1
    ):
        singles[n] = dict(
            card(n, "side"),
            id=f"S{n}",
            topic="t1",
            prompt=f"Can {subject} win a synthetic trial?",
        )
    for n in (1, 2):
        singles[n]["short"] = f"s{n}-{version}"
    scores = [score_daily_card_taste(c) for c in singles.values()]
    assert min(scores[:2]) > max(scores[2:]) and min(scores) >= 0.52

    for n in (52, 53):
        card(n, "side")

    def pair(n, left, right):
        result = dict(card(40 + n, "versus"), id=f"V{n}", topic="t1")
        for leg, mid in zip(result["options"], (left, right)):
            leg.update(market_id=mid, outcome_name=details[mid]["outcomes"][0]["name"])
        return result

    s1, s2, s3, s4, s5, s6 = singles.values()
    v1, v2, v3 = pair(1, 1, 52), pair(2, 2, 53), pair(3, 3, 4)
    medium = [
        dict(card(i, "leader" if i == 7 else "four"), topic="t2") for i in range(7, 12)
    ]
    hard = [dict(card(i, "chance"), topic="t3") for i in range(12, 17)]

    def reprice(as_of):
        for detail in details.values():
            for outcome in detail["outcomes"]:
                outcome["last_updated"] = as_of

    days = {}
    # Both historical days build with no spares. Picking S1, S2 and either
    # S3 or S4 on the new day would eliminate every possible versus.
    for age, easy in ((9, [s3, v1, s4, v2, s5]), (17, [s1, v3, s2, s6, s5])):
        as_of = _Clock.now(UTC) - timedelta(days=age)
        reprice(as_of)
        prior = {**entry, "step_cards": {"easy": easy, "medium": medium, "hard": hard}}
        daily.build_daily_pack(as_of.date(), prior, details, as_of)
        days[as_of.date().isoformat()] = prior
    reprice(_Clock.now(UTC))
    return {"days": days}, details


async def _freeze(monkeypatch, schedule, details):
    priced = set()

    async def load(db, ids):
        assert priced.isdisjoint(ids)
        priced.update(ids)
        return {mid: details[mid] for mid in ids}

    db = MagicMock()
    db.scalar = AsyncMock(
        side_effect=lambda _: db.add.call_args.args[0] if db.add.called else None
    )
    db.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    db.commit = AsyncMock()
    monkeypatch.setattr(daily, "load_site_market_details", load)
    try:
        edition = await daily.get_or_freeze_daily_edition(db, schedule=schedule)
    except daily.GuessEditionUnscheduledError:
        return False
    cards = edition.pack_json["cards"]
    assert len(cards) == 15
    assert any(c["ours"] for c in cards[:5])
    return True


async def test_taste_protects_a_pair_without_losing_any_playable_seed(monkeypatch):
    monkeypatch.setattr(daily, "datetime", _Clock)
    monkeypatch.setattr(daily, "_draw_random_games_curve", lambda *_: {})
    legacy, ranked = set(), set()
    # Vary only two short labels to change seeded order within one taste tier.
    for version in range(20, 40):
        schedule, details = _stock(version)
        for flag, served in (("0", legacy), ("1", ranked)):
            monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, flag)
            if await _freeze(monkeypatch, schedule, details):
                served.add(version)
    assert len(legacy) == 19
    assert ranked >= legacy
    assert len(ranked) == 20


async def test_rejected_ranked_pack_replays_seeded_order_once_on_same_prices(monkeypatch):
    monkeypatch.setattr(daily, "datetime", _Clock)
    monkeypatch.setattr(daily, "_draw_random_games_curve", lambda *_: {})
    monkeypatch.delenv(LIVE_TASTE_SCORING_ENABLED_ENV, raising=False)
    schedule, details = _stock(21)
    synthesize = daily.synthesize_daily_schedule_day
    attempts = []

    def force_bad_order(*args, **kwargs):
        seeded = kwargs.get("_seeded_only", False)
        attempts.append(seeded)
        entry = synthesize(*args, **kwargs)
        if not seeded:
            # Recreate the rejected five-single order independently of the
            # pair reservation. All prices and all spares remain available.
            easy = entry["step_cards"]["easy"] + entry["spares"]["easy"]
            easy.sort(key=lambda card: card["kind"] == "versus")
            entry["step_cards"]["easy"], entry["spares"]["easy"] = easy[:5], easy[5:]
        return entry

    monkeypatch.setattr(daily, "synthesize_daily_schedule_day", force_bad_order)
    assert await _freeze(monkeypatch, schedule, details)
    assert attempts == [False, True]

    # Precheck must count the same successful selection as freeze.
    attempts.clear()
    monkeypatch.setattr(precheck, "synthesize_daily_schedule_day", force_bad_order)
    db = MagicMock()
    db.scalar = AsyncMock(return_value=None)
    db.scalars = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=[])))
    day = _Clock.now(UTC).date()
    assert precheck._freeze_moment_utc(day) == _Clock.now(UTC)
    check = await precheck.precheck_tomorrow_daily_pack(
        db, target_day=day, now_utc=_Clock.now(UTC) - timedelta(hours=5),
        schedule=schedule, market_details=details, file_issues=False,
    )
    assert attempts == [False, True]
    assert check["fallback_ready"] and not check["rule_faults"]

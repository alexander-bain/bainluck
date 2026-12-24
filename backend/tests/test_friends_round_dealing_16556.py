"""What a friends-and-family round deals, and how picks are added up (#16556, 2A and 3A).

* Only live public markets that pass the card policy. Never a private draft, a card
  kept back for the owner's own blind test, or a market with no current number.
* At most 15% of the pairs a person is ever dealt are explore pairs, each tagged.
* The three views (Alex, friends and family, everyone) are the same picks, and add up.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.models.models import FuturesMarket, FuturesOutcome
from app.routes import futures as futures_routes
from app.services import friends_round_service as rounds
from app.services import pick_results
from app.utils import friends_round as rules
from app.utils.card_explore_policy import MAX_EXPLORE_SHARE

NOW = datetime(2024, 5, 1, 12, 0, tzinfo=UTC)
PROFILE = {
    "topic": "entertainment",
    "geography": "us",
    "entities": [{"name": "an invented thing"}],
    "story_key": "story:invented",
    "stakes": 3,
    "breadth": 5,
    "oddity": 4,
    "junk_flags": [],
}


def pool_card(n: int, percent: int, guess: str | None = None) -> rules.PoolCard:
    card = {
        "market_id": n,
        "title": f"Will invented place {n} open its doors?",
        "kind": rules.YES_NO,
        "options": rules.yes_no_options(percent),
    }
    facts = PROFILE | {
        "topic": ("entertainment", "tech", "culture")[n % 3],
        "story_key": f"story:invented-{n}",
        "entities": [{"name": f"invented place {n}"}],
    }
    leg = rules.make_leg(
        card,
        facts,
        volume_24h=1000,
        guess=None if guess is None else Decimal(guess),
    )
    return rules.PoolCard(card, leg)


def play(pool, times: int, seen_titles=()) -> list[rules.DealtPair]:
    """Many rounds in a row for one person, with their history carried along."""
    dealt: list[rules.DealtPair] = []
    for n in range(times):
        cards = [card for pair in dealt for card in (pair.a, pair.b)]
        dealt += rules.deal(
            pool,
            seed=f"person:{n}",
            seen=[card["market_id"] for card in cards],
            seen_titles=[*seen_titles, *(rules.title_key(c["title"]) for c in cards)],
            prior_pairs=len(dealt),
            prior_explore=sum(rules.is_explore(pair.arm) for pair in dealt),
        )
        explored = sum(rules.is_explore(pair.arm) for pair in dealt)
        assert explored <= MAX_EXPLORE_SHARE * len(dealt), f"after round {n + 1}"
    return dealt


# ── 2A: the 15% ────────────────────────────────────────────────────────────


def test_explore_pairs_never_pass_15_percent_of_what_a_person_is_dealt():
    # People expect every one of these to be a coin flip, whatever the market says.
    pool = [pool_card(n, 12 + (n * 7) % 76, "0.5") for n in range(400)]
    dealt = play(pool, 20)
    arms = Counter(pair.arm for pair in dealt)
    assert len(dealt) == 120
    # It does explore. A cap that is met by never exploring would prove nothing.
    assert 10 <= arms["explore_wide_spread"] <= 18
    assert set(arms) == {"exploit", "explore_wide_spread"}
    for pair in dealt:
        assert (31 <= pair.gap <= 55) is rules.is_explore(pair.arm)


def test_nothing_is_explored_until_enough_people_have_guessed_on_a_card():
    pool = [pool_card(n, 18 + n % 5 if n % 2 else 60 + n % 5) for n in range(200)]
    assert {pair.arm for pair in play(pool, 8)} <= {"exploit"}
    assert rules.crowd_guess(["yes", "no", "yes"]) is None
    assert rules.crowd_guess(["yes", "no", "yes", "no"]) == Decimal("0.5000")
    # A number from the older pages counts as itself, and one side never sounds certain.
    assert rules.crowd_guess([50, 50, 50, 50]) == Decimal("0.5000")
    assert rules.crowd_guess(["yes"] * 4) == Decimal("0.8333")


def test_a_main_pair_is_two_of_a_kind_8_to_30_points_apart():
    pool = [pool_card(n, 12 + (n * 7) % 76) for n in range(120)]
    dealt = play(pool, 6)
    assert len(dealt) == 36
    for pair in dealt:
        assert pair.a["kind"] == pair.b["kind"]
        apart = abs(rules.leading_percent(pair.a) - rules.leading_percent(pair.b))
        assert 8 <= apart == pair.gap <= 30


def test_the_same_words_from_two_venues_are_one_card():
    pool = [pool_card(n, 12 + (n * 7) % 76) for n in range(60)]
    copies = [
        rules.PoolCard(
            {**c.card, "market_id": 1000 + c.market_id},
            replace(c.leg, market_id=str(1000 + c.market_id)),
        )
        for c in pool
    ]
    dealt = play(pool + copies, 4)
    titles = [card["title"] for pair in dealt for card in (pair.a, pair.b)]
    assert len(titles) == len(set(titles)) > 20
    seen_title = rules.title_key(pool[0].card["title"])
    left = play(pool + copies, 1, seen_titles=[seen_title])
    assert pool[0].card["title"] not in {c["title"] for p in left for c in (p.a, p.b)}


def test_too_few_cards_is_no_round_and_not_a_thin_one():
    pool = [pool_card(n, 20 if n % 2 else 40) for n in range(4)]
    assert rules.deal(pool, seed="x") == []
    assert len(rules.deal(pool, seed="x", pairs=1)) == 1  # a warm-up needs only one


def test_a_card_leaves_without_its_numbers():
    card = pool_card(1, 37).card
    assert "37" not in str(rules.public_card(card))
    assert [o["label"] for o in rules.public_card(card)["options"]] == ["Yes", "No"]


# ── Where cards come from ──────────────────────────────────────────────────


class Reads:
    """Answers a read with set rows, and keeps the SQL it was asked for."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.sql: list[str] = []

    async def execute(self, statement):
        self.sql.append(str(statement.compile(dialect=postgresql.dialect())))
        rows = self.answers.pop(0) if self.answers else []
        return SimpleNamespace(
            all=lambda: rows,
            scalars=lambda: SimpleNamespace(all=lambda: rows),
        )


def market(n: int, percent: int, *, name: str | None = None) -> FuturesMarket:
    row = FuturesMarket(
        id=n,
        source="kalshi",
        external_id=f"INVENTED-{n}",
        name=name or f"Will invented place {n} open its doors?",
        category="entertainment",
        llm_sport_category="entertainment",
        status="open",
        volume_24h=5000,
        market_metadata={},
        mutually_exclusive=True,
    )
    row.outcomes = [
        FuturesOutcome(
            id=n * 10 + i,
            market_id=n,
            external_id=f"INVENTED-{n}-{label}",
            name=label,
            current_probability=chance,
            last_updated=datetime.now(UTC),
        )
        for i, (label, chance) in enumerate(
            (("Yes", percent / 100), ("No", 1 - percent / 100)), start=1
        )
    ]
    return row


def listed(n: int, **extra) -> tuple:
    """One row of the shortlist read: a market and the facts stored with it."""
    facts = {"schema_version": 2, **PROFILE, "story_key": f"story:{n}", **extra}
    name = f"Will invented place {n} open its doors?"
    return (n, name, "entertainment", None, "kalshi", f"INVENTED-{n}", 5000, facts)


@pytest.fixture(autouse=True)
def nothing_kept_back(monkeypatch):
    """The owner's blind test keeps a random share of all markets, these included."""
    monkeypatch.setattr(rounds, "fun_reserved", lambda _set, _key: False)


@pytest.mark.asyncio
async def test_cards_come_from_public_markets_only(monkeypatch):
    """Two tables of markets and the picks already saved. No draft set is ever read."""

    async def nothing_withheld(_db, _markets):
        return {}

    monkeypatch.setattr(
        futures_routes, "withheld_price_outcome_ids_for_markets", nothing_withheld
    )
    db = Reads([listed(1), listed(2)], [market(1, 40), market(2, 55)], [])
    pool = await rounds.build_pool(db, NOW)
    assert sorted(entry.market_id for entry in pool) == [1, 2]
    for sql in db.sql:
        tables = {word for word in sql.split() if word.endswith("s") and "_" in word}
        assert not {t for t in tables if "draft" in t or "durable" in t}, sql
    assert "futures_markets.status = " in db.sql[0]
    assert "futures_markets.event_id IS NULL" in db.sql[0]


@pytest.mark.asyncio
async def test_a_card_kept_back_for_the_owners_blind_test_is_not_dealt(monkeypatch):
    kept_back = rounds.fun_item_key(("kalshi", "INVENTED-2"))
    monkeypatch.setattr(rounds, "fun_reserved", lambda _set, key: key == kept_back)
    rows = await rounds._shortlist(Reads([listed(1), listed(2), listed(3)]), NOW)
    assert [market_id for market_id, _p, _v in rows] == [1, 3]


@pytest.mark.asyncio
async def test_an_unrated_or_dull_market_is_left_out():
    rows = [listed(1), listed(2, breadth=None), listed(3, breadth=1, oddity=1)]
    kept = await rounds._shortlist(Reads(rows), NOW)
    assert [market_id for market_id, _p, _v in kept] == [1]


@pytest.mark.asyncio
async def test_the_number_is_the_one_the_markets_own_page_shows(monkeypatch):
    """And one market that cannot be drawn never empties the round."""

    async def one_withheld(_db, _markets):
        return {}

    monkeypatch.setattr(
        futures_routes, "withheld_price_outcome_ids_for_markets", one_withheld
    )
    from app.routes import events

    real = events._format_futures_for_search

    def site_card(row, withheld):
        if row.id == 2:
            raise KeyError("an unexpected shape")
        return real(row, withheld)

    monkeypatch.setattr(events, "_format_futures_for_search", site_card)
    markets = [market(1, 37), market(2, 50), market(3, 97)]
    cards = await rounds.price_cards(Reads(markets), [1, 2, 3])
    # 2 broke. 3 is all but decided, so there is nothing to guess.
    assert set(cards) == {1}
    assert cards[1]["options"] == rules.yes_no_options(37)
    assert cards[1]["title"] == real(markets[0], None)["name"]


# ── Reading the cards once for everybody ───────────────────────────────────


@pytest.fixture
def pool_reads(monkeypatch):
    """Counts the reads of the pool, and can make them fail."""
    seen = SimpleNamespace(count=0, fail=False)

    @contextlib.asynccontextmanager
    async def a_session():
        yield None

    async def build_pool(_db):
        seen.count += 1
        await asyncio.sleep(0)
        if seen.fail:
            raise ConnectionError("the database went away")
        return [pool_card(n, 40) for n in range(3)] + [pool_card(9, 40, "0.5")]

    monkeypatch.setattr("app.services.database.async_session_maker", a_session)
    monkeypatch.setattr(rounds, "build_pool", build_pool)
    monkeypatch.setattr(rounds, "_pool", None)
    monkeypatch.setattr(rounds, "_pool_lock", asyncio.Lock())
    return seen


@pytest.mark.asyncio
async def test_a_group_that_opens_a_link_together_costs_one_read(pool_reads):
    pools = await asyncio.gather(*(rounds.load_pool() for _ in range(6)))
    assert pool_reads.count == 1
    assert all(pool is pools[0] for pool in pools)
    assert await rounds.cards_ready() == {"ready": 4, "explorable": 1}


@pytest.mark.asyncio
async def test_an_hour_old_pool_stands_in_for_a_failed_read_and_no_longer(
    pool_reads, monkeypatch
):
    old = [pool_card(1, 40)]
    pool_reads.fail = True
    monkeypatch.setattr(rounds, "_pool", (time.monotonic() - 3000, old))
    assert await rounds.load_pool() is old
    monkeypatch.setattr(rounds, "_pool", (time.monotonic() - 4000, old))
    with pytest.raises(rounds.RoundUnavailable):
        await rounds.load_pool()
    assert await rounds.cards_ready() is None
    assert pool_reads.count == 3


# ── Scoring ────────────────────────────────────────────────────────────────


def test_a_guess_is_right_when_nothing_is_likelier():
    card = pool_card(1, 40).card
    right, wrong = (rules.score_guess(card, option) for option in ("no", "yes"))
    assert (right["right"], right["off"]) == (True, 0)
    assert (wrong["right"], wrong["off"]) == (False, 20)
    tie = {**card, "options": rules.yes_no_options(50)}
    assert all(rules.score_guess(tie, option)["right"] for option in ("yes", "no"))
    with pytest.raises(ValueError):
        rules.score_guess(card, "maybe")


@pytest.mark.parametrize(
    ("streak", "last_day", "after", "shown"),
    [
        (0, None, 1, 0),
        (4, "2024-05-01", 4, 4),  # a second round today
        (4, "2024-04-30", 5, 4),  # yesterday: it goes on, and still shows today
        (4, "2024-04-28", 1, 0),  # a missed day ends it
    ],
)
def test_a_streak_is_days_in_a_row(streak, last_day, after, shown):
    today, yesterday = rounds._days(NOW)
    assert (today, yesterday) == ("2024-05-01", "2024-04-30")
    assert rules.next_streak(streak, last_day, today, yesterday) == after
    assert rules.shown_streak(streak, last_day, today, yesterday) == shown


def test_a_streak_day_ends_at_midnight_pacific_time():
    just_before = datetime(2024, 5, 2, 6, 59, tzinfo=UTC)
    assert rounds._days(just_before)[0] == "2024-05-01"
    assert rounds._days(just_before + timedelta(minutes=1))[0] == "2024-05-02"


def test_the_closing_line_is_true_of_the_round():
    card = pool_card(1, 40).card
    right, wrong = (rules.score_guess(card, option) for option in ("no", "yes"))
    lines = {
        name: rules.closing_line(answers)
        for name, answers in (
            ("all", [right] * 12),
            ("few", [right] * 4 + [wrong] * 8),
            ("most", [right] * 10 + [wrong] * 2),
            ("some", [right] * 7 + [wrong] * 5),
        )
    }
    assert "Every guess right" in lines["all"]
    assert "underdogs" in lines["few"]
    assert len(set(lines.values())) == 4
    result = rules.round_result([right, wrong], pairs=1, streak=2)
    assert (result["right"], result["guesses"], result["closest_miss"]) == (1, 2, 20)
    assert rules.round_result([right], pairs=1, streak=2)["closest_miss"] is None


# ── 3A: the three views ────────────────────────────────────────────────────


def pick(person, audience, verdict, *, a="1", b="2", expert=False, days=0, **extra):
    return {
        "expert": expert,
        "graded_at": NOW - timedelta(days=days),
        "user_id": person,
        "audience": audience,
        "verdict": verdict,
        "arm": "exploit",
        "deck_mode": "friends_round",
        "card_a_id": a,
        "card_b_id": b,
        "card_a_title": f"Card {a}",
        "card_b_title": f"Card {b}",
        "surprise_a": "0",
        "surprise_b": "20",
        **extra,
    }


def test_the_three_views_are_the_same_picks_and_add_up():
    picks = [
        pick("1", "alex", "a_better", expert=True),
        pick("7", "friends", "a_better"),
        pick("7", "friends", "both_great", days=9),
        pick("8", "friends", "both_dull", arm="explore_wide_spread"),
        # Older rows carry no audience, no arm, and a guess that was a number.
        pick("1", None, "b_better", expert=True, arm=None),
        pick("5", None, "a_better", arm=None),
        # The owner's private sets are counted nowhere, and that is said.
        pick("1", None, "a_better", expert=True, a="draft:one", b="draft:two"),
    ]
    out = pick_results.results(picks, now=NOW)
    views = {view["id"]: view for view in out["views"]}
    assert [v["label"] for v in out["views"]] == [
        "Alex",
        "Friends and family",
        "Everyone",
    ]
    assert {name: view["pairs"] for name, view in views.items()} == {
        "alex": 2,
        "friends": 3,
        "everyone": 6,  # the two of Alex's, the three friends' and one paid helper's
    }
    assert out["private_pairs_left_out"] == 1 and out["cut"] is False
    assert "draft" not in str(out["views"])

    friends = views["friends"]
    assert friends["people"] == 2 and friends["pairs_last_7_days"] == 2
    told = (friends["one_was_more_fun"], friends["both"], friends["neither"])
    assert told == (1, 1, 1)
    assert (friends["guesses"], friends["right"]) == (6, 3)
    assert friends["arms"] == [
        {"arm": "exploit", "pairs": 2, "neither": 0},
        {"arm": "explore_wide_spread", "pairs": 1, "neither": 1},
    ]
    # Card 1 was fun two times in three, card 2 one time in three.
    assert [(c["market_id"], c["fun"], c["shown"]) for c in friends["most_fun"]] == [
        (1, 2, 3)
    ]
    assert [(c["market_id"], c["fun"], c["shown"]) for c in friends["least_fun"]] == [
        (2, 1, 3)
    ]


def test_more_picks_than_can_be_read_is_said_out_loud(monkeypatch):
    monkeypatch.setattr(pick_results, "MAX_ROWS", 2)
    out = pick_results.results([pick("7", "friends", "a_better")] * 3, now=NOW)
    assert out["cut"] is True and out["views"][2]["pairs"] == 2

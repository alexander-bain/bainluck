"""A grouped card that nobody gets yet prints the percent of the page it opens (#14071).

Every market is made up and goes through two pieces of real server code: the builder of
the card and the market's own page. The prices add up to more or less than 100, so a card
that rounds by itself prints another number.
"""

import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from app.models.models import FuturesMarket, FuturesOutcome
from app.routes import futures
from app.utils.big_movers_today import select_big_movers_today
from app.utils.biggest_movers import select_biggest_movers
from app.utils.ceremony_award_categories import select_ceremony_award_categories
from app.utils.cross_domain_yardsticks import select_cross_domain_yardsticks
from app.utils.graded_card import rendered_duel_percents
from app.utils.headliners_and_hosts import select_headliners_and_hosts
from app.utils.league_award_ladders import select_league_award_ladders
from app.utils.league_division_races import select_league_division_races
from app.utils.long_shot_movers import select_long_shot_movers
from app.utils.opening_weekend_slate import select_opening_weekend_slate
from app.utils.roundup_page_percent import (
    game_side_percent,
    percent_on_its_page,
    percent_text,
    whole_percent,
)
from app.utils.series_hub import select_series_hub
from app.utils.team_active_streaks import select_team_active_streaks
from app.utils.tech_ai_race import select_tech_ai_race
from app.utils.window_events_upsets import select_window_events_upsets

NOW = datetime(2097, 3, 1, 10, 0, tzinfo=UTC)


class _AnyDatetime(type(datetime)):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


class _Clock(datetime, metaclass=_AnyDatetime):
    """The page reads the made-up day, so no calendar date can turn these red."""

    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _made_up_day(monkeypatch):
    monkeypatch.setattr(futures, "datetime", _Clock)


def _market(market_id: int, name: str, answers: dict[str, float], **more) -> dict:
    move = more.pop("move", None)
    return {
        "id": market_id,
        "source": "polymarket",
        "status": "open",
        "name": name,
        "category": "culture",
        "mutually_exclusive": True,
        "volume": 90000,
        "volume_24h": 9000,
        "updated_at": NOW.isoformat(),
        "price_observed_at": NOW.isoformat(),
        "prices_updated_at": NOW.isoformat(),
        "last_trade_at": NOW.isoformat(),
        "outcomes": [
            {
                "id": market_id * 10 + place,
                "name": answer,
                "probability": price,
                **(move(answer, price) if move else {}),
            }
            for place, (answer, price) in enumerate(answers.items())
        ],
        **more,
    }


def _page(market: dict) -> dict[str, int]:
    """What the market's own page prints, by the name of the answer."""
    row = FuturesMarket(
        id=market["id"],
        name=market["name"],
        status="open",
        source=market["source"],
        external_id=f"made-up-{market['id']}",
        category="culture",
        mutually_exclusive=market["mutually_exclusive"],
        market_type="field",
        volume_24h=9000,
        created_at=NOW - timedelta(days=30),
        updated_at=NOW,
        resolution_date=NOW + timedelta(days=300),
        outcomes=[
            FuturesOutcome(
                id=out["id"],
                market_id=market["id"],
                name=out["name"],
                external_id=f"made-up-{out['id']}",
                current_probability=out["probability"],
                probability_change_24h=0.0,
                rank=place,
                last_updated=NOW,
            )
            for place, out in enumerate(market["outcomes"], start=1)
        ],
    )
    return {
        out["name"]: (
            whole_percent(out["probability"])
            if out.get("rendered_percent") is None
            else out["rendered_percent"]
        )
        for out in futures._format_market_detail(row, [], set())["outcomes"]
    }


def _best(market: dict) -> list[str]:
    return [
        out["name"]
        for out in sorted(market["outcomes"], key=lambda out: -out["probability"])
    ]


def _field(rng: random.Random, names: list[str], *, top: float) -> dict[str, float]:
    """A leader near ``top`` and followers well below it, on a grid of half per cents."""
    lead = round(top + rng.randrange(-6, 7) * 0.005, 4)
    left = rng.uniform(0.92, 1.12) - lead
    shares = sorted((rng.uniform(0.5, 1.5) for _ in names[1:]), reverse=True)
    prices = [round(left * share / sum(shares) * 200) / 200 for share in shares]
    prices = [min(price, round(lead - 0.02, 4)) for price in prices]
    return dict(zip(names, [lead, *prices], strict=True))


PEOPLE = ["Mara Quill", "Oren Tash", "Ilse Varn", "Pell Dorrin"]


def _ai(rng):
    names = (
        "Which company has the best AI model end of November?",
        "Which company has best AI model end of 2029?",
        "Which AI company will have the best coding model at the end of 2029?",
    )
    labs = ["Google", "Anthropic", "OpenAI", "xAI"]
    markets = [
        _market(300 + i, name, _field(rng, labs, top=0.5), category="tech")
        for i, name in enumerate(names)
    ]
    return markets, select_tech_ai_race(markets, now=NOW, min_benchmarks=3)


def _divisions(rng):
    clubs = {
        "Southeast": ["Atlanta", "Miami", "Orlando", "Charlotte"],
        "Northwest": ["Oklahoma City", "Minnesota", "Portland", "Denver"],
        "Southwest": ["San Antonio", "Houston", "Dallas", "Memphis"],
        "Pacific": ["Golden State", "Phoenix", "Sacramento", "Los Angeles Lakers"],
    }
    markets = [
        _market(
            320 + i,
            f"Pro Basketball {division} Division Winner",
            _field(rng, names, top=0.45),
            sport="basketball_nba",
        )
        for i, (division, names) in enumerate(clubs.items())
    ]
    return markets, select_league_division_races(markets, now=NOW)


def _awards(rng):
    awards = (
        "MVP",
        "Defensive Player of the Year",
        "Rookie of the Year",
        "Coach of the Year",
    )
    markets = [
        _market(
            340 + i,
            f"Pro Basketball {award} Winner",
            _field(rng, PEOPLE, top=0.45),
            sport="basketball_nba",
        )
        for i, award in enumerate(awards)
    ]
    return markets, select_league_award_ladders(markets, now=NOW)


def _ceremony(rng):
    categories = ("Album of the Year", "Song of the Year", "Record of the Year")
    markets = [
        _market(
            360 + i, f"Grammys 2097: {category} Winner", _field(rng, PEOPLE, top=0.45)
        )
        for i, category in enumerate(categories)
    ]
    return markets, select_ceremony_award_categories(markets, now=NOW)


def _openings(rng):
    films = ("Ashfern", "The Long Ferry", "Paper Harbor")
    brackets = ["16m-19m", "19m-22m", "22m-25m", "<16m"]
    markets = [
        _market(
            380 + i,
            f'"{film}" Opening Weekend Box Office',
            _field(rng, brackets, top=0.5),
        )
        for i, film in enumerate(films)
    ]
    return markets, select_opening_weekend_slate(markets, now=NOW)


LEADER_CARDS: dict[str, Callable] = {
    "AI race": _ai,
    "division races": _divisions,
    "award ladders": _awards,
    "ceremony categories": _ceremony,
    "opening weekend": _openings,
}


@pytest.mark.parametrize("card", LEADER_CARDS)
def test_a_card_of_leaders_prints_each_page(card):
    differed = 0
    for seed in range(40):
        markets, built = LEADER_CARDS[card](random.Random(seed))
        by_id = {market["id"]: market for market in markets}
        assert len(built.rows) >= 3, built
        for row in built.rows:
            market = by_id[row["market_id"]]
            page, (first, second, *_) = _page(market), _best(market)
            assert row["rendered_percent"] == page[first], (seed, row, market)
            if "runner_up_label" in row:
                assert row["runner_up_label"].endswith(f" {page[second]}%")
            top = max(out["probability"] for out in market["outcomes"])
            differed += round(top * 100) != page[first]
    # The examples do catch a card that rounds by itself.
    assert differed > 20


def test_the_sentences_print_the_same_percents_as_the_rows():
    for seed in range(40):
        rng = random.Random(seed)
        _, races = _divisions(rng)
        first = races.rows[0]
        runner = int(first["runner_up_label"].rsplit(" ", 1)[1].rstrip("%"))
        sentence = races.sections[0]["context_line"]
        gap = first["rendered_percent"] - runner
        assert f"at {first['rendered_percent']}%" in sentence
        assert f"{gap} points ahead" in sentence or "point ahead" in sentence
        _, films = _openings(rng)
        for row in films.rows[:2]:
            assert (
                f"{row['rendered_percent']}% for {row['bracket']}"
                in films.sections[0]["context_line"]
            )


@pytest.mark.parametrize("several_can_appear", [False, True])
def test_hosts_share_100_and_guests_do_not(several_can_appear):
    family, name = (
        (
            "big_game_halftime_performers",
            "Who will be in the 2097 Big Game halftime show?",
        )
        if several_can_appear
        else ("ceremony_host", "Who will host the 199th Oscars?")
    )
    market = _market(
        400,
        name,
        dict(zip(PEOPLE, (0.44, 0.285, 0.165, 0.045), strict=True)),
        mutually_exclusive=not several_can_appear,
    )
    built = select_headliners_and_hosts([market], family=family, min_contenders=3)
    page = _page(market)
    assert {row["artist"]: row["rendered_percent"] for row in built.rows} == {
        row["artist"]: page[row["artist"]] for row in built.rows
    }
    top, second = built.rows[:2]
    assert top["rendered_percent"] == (44 if several_can_appear else 47)
    if not several_can_appear:
        gap = top["rendered_percent"] - second["rendered_percent"]
        assert f"{gap} points ahead" in built.sections[0]["context_line"]


def _dated_move(answer, price):
    moved = answer in PEOPLE[:1]
    return {
        "movement": 0.09 if moved else 0.0,
        "probability_change_24h": 0.09 if moved else 0.0,
        "prior_24h_probability": 0.05 if moved else price,
    }


@pytest.mark.parametrize("select", [select_big_movers_today, select_long_shot_movers])
def test_a_card_of_moves_prints_each_page(select):
    markets = [
        _market(
            420 + i,
            f"Who wins the {prize}?",
            dict(zip(PEOPLE, prices, strict=True)),
            category=category,
            move=_dated_move,
        )
        for i, (prize, category, prices) in enumerate(
            (
                ("Ashfern Ferry Race", "culture", (0.165, 0.415, 0.315, 0.185)),
                ("Paper Harbor Prize", "tech", (0.145, 0.445, 0.305, 0.185)),
                ("Long Lantern Contest", "politics", (0.175, 0.385, 0.335, 0.175)),
            )
        )
    ]
    built = select(markets, now=NOW)
    assert len(built.rows) == 3, built
    by_id = {market["id"]: market for market in markets}
    for row in built.rows:
        assert row["rendered_percent"] == _page(by_id[row["market_id"]])[PEOPLE[0]]
    top = built.rows[0]
    assert f"{top['rendered_percent']}%" in built.sections[0]["context_line"]


def test_things_about_as_likely_go_by_the_page():
    """At 45 / 40 / 27 the page says 40, so the market belongs under 40 and not 45."""
    prices = {
        "culture": (0.45, 0.4, 0.27),
        "politics": (0.4, 0.33, 0.27),
        "tech": (0.402, 0.32, 0.278),
    }
    markets = [
        _market(
            440 + i,
            f"Who wins the {category} prize?",
            dict(zip(PEOPLE, row, strict=False)),
            category=category,
        )
        for i, (category, row) in enumerate(prices.items())
    ]
    built = select_cross_domain_yardsticks(markets, now=NOW)
    # The scan takes the centre nearest an even chance that is still within 1.5 points.
    assert "about 41% likely" in built.title
    by_id = {market["id"]: market for market in markets}
    assert {row["market_id"]: row["rendered_percent"] for row in built.rows} == {
        market_id: _page(market)[PEOPLE[0]] for market_id, market in by_id.items()
    }


def _window(price_then: float, answers: dict[str, float], market_id: int, league: str):
    now_price = answers["Yes"]
    reading = {"basis": "single_polymarket", "sources": ["polymarket"]}
    return _market(
        market_id,
        f"Will the {league} ferry sail?",
        answers,
        league=league,
        outcome_name="Yes",
        created_at=NOW - timedelta(days=60),
        resolution_date=NOW + timedelta(days=60),
        start_observation={
            **reading,
            "observed_at": NOW - timedelta(hours=24),
            "probability": price_then,
        },
        now_observation={**reading, "observed_at": NOW, "probability": now_price},
    )


def test_the_movers_card_prints_each_page_while_the_page_shows_that_reading():
    markets = [
        _window(0.55, {"Yes": 0.795, "No": 0.205}, 460, "Ashfern"),
        _window(0.40, {"Yes": 0.655, "No": 0.345}, 461, "Dorrin"),
        _window(0.35, {"Yes": 0.575, "No": 0.425}, 462, "Varn"),
    ]
    built = select_biggest_movers(markets, window_key="today", now=NOW)
    percents = {row["market_id"]: row["rendered_percent"] for row in built.rows}
    assert percents == {market["id"]: _page(market)["Yes"] for market in markets}
    assert percents[460] == 79
    for row, member in zip(built.rows, built.members, strict=True):
        assert row["delta_points"] == row["rendered_percent"] - row["start_percent"]
        assert member["card"]["rendered_percent"] == row["rendered_percent"]

    # The page has moved on: the card's reading is on no page and is rounded as usual.
    markets[0]["outcomes"][0]["probability"] = 0.81
    built = select_biggest_movers(markets, window_key="today", now=NOW)
    assert {r["market_id"]: r["rendered_percent"] for r in built.rows}[460] == 80


def _live_series(**market_changes) -> list[dict]:
    markets = [
        _market(
            480, "Series Winner: Ashfern vs Dorrin", {"Ashfern": 0.625, "Dorrin": 0.415}
        ),
        _market(
            481,
            "Series Exact Score: Ashfern vs Dorrin",
            {
                "Ashfern 2-0": 0.385,
                "Ashfern 2-1": 0.265,
                "Dorrin 2-1": 0.215,
                "Dorrin 2-0": 0.165,
            },
        ),
        _market(
            482,
            "Series Total Games: Ashfern vs Dorrin",
            {"Over 2.5 total games": 0.485},
            mutually_exclusive=False,
        ),
    ]
    markets[0].update(market_changes)
    return markets


def _series_rows(markets: list[dict]) -> dict[int, dict]:
    built = select_series_hub(
        {"series_markets": markets, "games": [], "prop_markets": []},
        rule={"team_a": "Ashfern", "team_b": "Dorrin", "best_of": 3},
        now=NOW,
    )
    return {row["market_id"]: row for row in built.rows}


def test_the_series_card_prints_each_page_and_no_result_as_a_chance():
    markets = _live_series()
    rows = _series_rows(markets)
    assert set(rows) == {480, 481, 482}
    for market in markets:
        page, best = _page(market), _best(market)[0]
        row = rows[market["id"]]
        assert row["rendered_percent"] == page[best]
        assert row["rendered_probability"] == f"{page[best]}%"
    # Python's own round() would print 62, 38 and 48.
    assert [rows[i]["rendered_percent"] for i in (480, 481, 482)] == [60, 37, 49]

    decided = _live_series(status="settled")
    decided[0]["outcomes"] = [
        {"id": 4800, "name": "Ashfern", "probability": 1.0, "is_winner": True},
        {"id": 4801, "name": "Dorrin", "probability": 0.0, "is_winner": False},
    ]
    assert set(_series_rows(decided)) == {481, 482}


def _game(event_id: int, sport: str, home: str, away: str, **more) -> dict:
    return {
        "id": event_id,
        "sport": sport,
        "home_team": home,
        "away_team": away,
        **more,
    }


@pytest.mark.parametrize("home_now", [0.525, 0.565, 0.605, 0.997])
def test_an_upset_row_adds_up(home_now):
    games = [
        _game(
            500 + i,
            sport,
            f"{home} Owls",
            f"{away} Rams",
            status="live",
            home_win_probability=home_now,
            pregame_home_win_probability=0.345,
            home_score=3,
            away_score=1,
        )
        for i, (sport, home, away) in enumerate(
            (
                ("basketball_nba", "Ashfern", "Dorrin"),
                ("icehockey_nhl", "Varn", "Tash"),
                ("americanfootball_nfl", "Quill", "Pell"),
            )
        )
    ]
    built = select_window_events_upsets(games)
    assert len(built.rows) == 3, built
    for row in built.rows:
        assert [100 - row["rendered_percent"], row["rendered_percent"]] == (
            rendered_duel_percents(1 - home_now, home_now)
        )
        assert row["swing_points"] == row["rendered_percent"] - row["pregame_percent"]
    if home_now == 0.997:
        assert ">99%" in built.sections[0]["context_line"]


@pytest.mark.parametrize("kind", ["W", "L"])
def test_a_streak_row_is_one_side_of_its_game(kind):
    teams = (("Ashfern Owls", 0.645), ("Varn Elks", 0.535), ("Quill Jays", 0.725))
    payload = {
        "team_streaks": [
            {
                "sport": "basketball_nba",
                "team": team,
                "streak_kind": kind,
                "streak_length": 6 + i,
            }
            for i, (team, _) in enumerate(teams)
        ],
        "upcoming_events": [
            _game(
                520 + i,
                "basketball_nba",
                f"Town{i} Rams",
                team,
                status="scheduled",
                hero_probability=round(1 - chance, 4),
                hero_probability_away=chance,
                commence_time=(NOW + timedelta(hours=5)).isoformat(),
                odds_updated_at=NOW.isoformat(),
            )
            for i, (team, chance) in enumerate(teams)
        ],
    }
    built = select_team_active_streaks(payload, now=NOW, streak_kind=kind)
    assert len(built.rows) == 3, built
    for row in built.rows:
        chance = teams[row["event_id"] - 520][1]
        away, home = rendered_duel_percents(chance, round(1 - chance, 4))
        assert row["rendered_percent"] == (away if kind == "W" else home)


def test_an_answer_is_known_by_its_name_and_its_price():
    market = _market(
        1,
        "Which one?",
        {"Mara": 0.43, "Oren": 0.265, "Ilse": 0.12, "Pell": 0.12, "Tash": 0.1},
    )
    page = _page(market)
    assert (page["Ilse"], page["Pell"]) == (12, 11)
    for name, price in (("Ilse", 0.12), ("Pell", 0.12), ("Mara", 0.43)):
        assert percent_on_its_page(price, (market,), name.__eq__) == page[name]
    # A blend of two venues is on neither page.
    assert percent_on_its_page(0.415, (market,), "Mara".__eq__) == 42
    # The linked market comes first.
    other = _market(2, "Which one?", {"Mara": 0.43, "Oren": 0.57})
    assert percent_on_its_page(0.43, (other, market), "Mara".__eq__) == 43
    assert (
        percent_on_its_page(0.43, (market, other), "Mara".__eq__) == page["Mara"] == 41
    )


PRICED = {"Mara": 0.44, "Oren": 0.285, "Ilse": 0.165}


@pytest.mark.parametrize(
    ("change", "answers"),
    [
        ({"mutually_exclusive": False}, PRICED),
        ({"mutually_exclusive": None}, PRICED),
        ({}, {**PRICED, "Pell": None}),
    ],
)
def test_a_list_that_shares_nothing_is_not_scaled(change, answers):
    whole = _market(1, "Which one?", PRICED)
    assert (
        percent_on_its_page(0.44, (whole,), "Mara".__eq__) == _page(whole)["Mara"] == 49
    )
    market = _market(1, "Which one?", answers, **change)
    assert (
        percent_on_its_page(0.44, (market,), "Mara".__eq__)
        == _page(market)["Mara"]
        == 44
    )


def test_a_short_list_is_not_scaled_up():
    whole = _market(1, "Which one?", PRICED)
    short = {**whole, "outcomes": None, "top_outcomes": whole["outcomes"]}
    assert percent_on_its_page(0.44, (short,), "Mara".__eq__) == 44


def test_an_unpriced_answer_does_not_stop_a_list_above_100():
    market = _market(
        1, "Which one?", {"Mara": 0.465, "Oren": 0.325, "Ilse": 0.285, "Pell": None}
    )
    assert (
        percent_on_its_page(0.465, (market,), "Mara".__eq__)
        == _page(market)["Mara"]
        == 43
    )


def test_the_words_at_the_ends_and_the_two_sides_of_a_game():
    assert percent_text(0.004, 0) == "<1%"
    assert percent_text(0.996, 100) == ">99%"
    assert (percent_text(0.0, 0), percent_text(1.0, 100)) == ("0%", "100%")
    assert percent_text(0.405, 40) == "40%"
    assert [whole_percent(p) for p in (0.405, 0.145, 0.565)] == [41, 15, 57]
    assert (game_side_percent(0.625, 0.375), game_side_percent(0.375, 0.625)) == (
        63,
        37,
    )

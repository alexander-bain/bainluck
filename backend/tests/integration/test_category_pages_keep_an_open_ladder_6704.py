"""#6704: a ladder of thresholds is not decided because its easiest step is.

Politics and Entertainment judged a ladder by its largest number. That is its
easiest step ("At least 40 · 99%"), a near-certainty for any ladder that starts
low enough to be worth listing, so the page threw the ladder out as decided
while its middle step was a coin flip. The gate now judges the number the card
leads with, and the card leads with the middle step.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils.ladder_headline import ladder_outcomes_from_the_median
from tests.integration.test_route_category_spotlight_featured_gate_uxp194 import (
    _MockResult,
    _outcome,
)

OPEN_LADDER = [0.99, 0.86, 0.55, 0.20, 0.04]
PAGES = [
    pytest.param(
        "/api/politics",
        "politics",
        "How many ambassadors will be confirmed this session?",
        id="politics",
    ),
    pytest.param(
        "/api/entertainment",
        "entertainment",
        "Harbor Lights · Rotten Tomatoes score",
        id="entertainment",
    ),
]


def market(market_id, name, legs, *, category, source="kalshi", exclusive=False):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=market_id,
        name=name,
        external_id=f"MOCK-{market_id}",
        source=source,
        category="news",
        llm_sport_category=category,
        outcomes=[
            _outcome(leg, price, outcome_id=market_id * 100 + i, rank=i)
            for i, (leg, price) in enumerate(legs, 1)
        ],
        market_metadata=None,
        mutually_exclusive=exclusive,
        resolution_date=now + timedelta(days=30),
        updated_at=now,
        volume=5000,
        volume_24h=1000,
        image_url=None,
        hook_description=None,
        status="open",
    )


def ladder(market_id, name, prices, *, category, source="kalshi"):
    legs = [(f"At least {40 + 10 * i}", p) for i, p in enumerate(prices)]
    return market(market_id, name, legs, category=category, source=source)


async def page(client, mock_db, path, markets):
    mock_db.execute.return_value = _MockResult(markets)
    response = await client.get(path)
    assert response.status_code == 200
    return response.json()


def rows_with(body, market_id):
    """Every row of the page's sections (not the comparison block) for a market."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("market_id") == market_id and "top_outcomes" in node:
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk({k: v for k, v in body.items() if k != "cross_source"})
    return found


@pytest.mark.parametrize("path, category, question", PAGES)
async def test_an_open_ladder_is_on_the_page_and_leads_with_its_middle_step(
    client, mock_db, path, category, question
):
    body = await page(
        client,
        mock_db,
        path,
        [ladder(1, question, OPEN_LADDER, category=category)],
    )
    rows = rows_with(body, 1)
    assert rows, "the ladder is still thrown out"
    for row in rows:
        shown = [(o["name"], o["prob"]) for o in row["top_outcomes"]]
        assert shown == [
            ("At least 60", 55.0),
            ("At least 70", 20.0),
            ("At least 80", 4.0),
        ]
        # What the card prints large, and what the section sorts by.
        assert row["prob"] == 55.0
        assert row["outcome_count"] == 5
        assert row.get("headline") is None
    assert body["total_markets"] >= 1
    # Trending reads the easiest step, so it does not take these ladders.
    assert [r for r in body.get("trending", []) if r["market_id"] == 1] == []


@pytest.mark.parametrize("path, category, question", PAGES)
@pytest.mark.parametrize(
    "legs",
    [
        [("At least 40", 0.999), ("At least 50", 0.995), ("At least 60", 0.985)],
        # From over 98% straight to under 50%: its card would still say 99%.
        [("At least 40", 0.99), ("At least 50", 0.40), ("At least 60", 0.20)],
        [("Yes", 0.99), ("No", 0.01)],
        [("Ada Birch", 0.99), ("Ben Cole", 0.60), ("Cal Dunn", 0.20)],
    ],
    ids=["every step decided", "no middle step", "a yes", "a field"],
)
async def test_a_decided_market_stays_out(
    client, mock_db, path, category, question, legs
):
    body = await page(
        client, mock_db, path, [market(2, question, legs, category=category)]
    )
    assert rows_with(body, 2) == []


@pytest.mark.parametrize(
    "path, category, question, section",
    [
        (
            "/api/politics",
            "politics",
            "How many ambassadors will be confirmed this session?",
            lambda body: body["themes"]["other"]["markets"],
        ),
        (
            "/api/entertainment",
            "entertainment",
            "How many ambassadors will visit the festival?",
            lambda body: body["cultural_moments"],
        ),
    ],
    ids=["politics", "entertainment"],
)
async def test_the_section_sorts_the_ladder_by_that_step(
    client, mock_db, path, category, question, section
):
    def field(market_id, name, prices):
        names = ["Ada Birch", "Ben Cole", "Cal Dunn", "Dov Ellis"]
        return market(
            market_id, name, list(zip(names, prices)), category=category, exclusive=True
        )

    open_field = field(11, "Who hosts the harbor gala?", [0.30, 0.28, 0.22, 0.20])
    nearly_over = field(12, "Who chairs the harbor gala?", [0.95, 0.03, 0.01, 0.01])
    easy = ladder(13, question, OPEN_LADDER, category=category)
    alone = await page(client, mock_db, path, [nearly_over, open_field])
    order = [r["market_id"] for r in section(alone)]
    assert order == [11, 12], "the control: most open first"

    body = await page(client, mock_db, path, [nearly_over, easy, open_field])
    assert [r["market_id"] for r in section(body)] == [11, 13, 12]
    # The ordinary fields are the rows they were.
    assert [r for r in section(body) if r["market_id"] != 13] == section(alone)


@pytest.mark.parametrize("path, category, question", PAGES)
async def test_the_two_venue_comparison_is_unchanged(
    client, mock_db, path, category, question
):
    """It compares easiest steps, so a ladder let in for its middle one stays out."""

    def pair(prices):
        return [
            ladder(21, question, prices, category=category),
            ladder(
                22,
                question,
                [p - 0.05 for p in prices],
                category=category,
                source="polymarket",
            ),
        ]

    let_in = await page(client, mock_db, path, pair([0.999, 0.86, 0.70, 0.56, 0.20]))
    # Politics folds the two venues' cards into one; either will do.
    assert rows_with(let_in, 21) or rows_with(let_in, 22)
    assert let_in["cross_source"] == []

    as_before = await page(client, mock_db, path, pair([0.97, 0.86, 0.70, 0.56, 0.20]))
    (card,) = as_before["cross_source"]
    assert (card["kalshi_market_id"], card["poly_market_id"]) == (21, 22)
    assert (card["kalshi"], card["poly"]) == (97.0, 92.0)


def test_the_rows_from_the_middle_step():
    def legs(prices, name="At least {}"):
        return [
            SimpleNamespace(name=name.format(40 + 10 * i), current_probability=p)
            for i, p in enumerate(prices)
        ]

    def names(outcomes):
        return [o.name for o in ladder_outcomes_from_the_median(outcomes, "How many?")]

    assert names(legs(OPEN_LADDER)) == ["At least 60", "At least 70", "At least 80"]
    assert names(legs([0.99, 0.6])) == ["At least 50"]
    # Nothing looser to leave out, no favoured step, no price, no ladder.
    assert names(legs([0.7, 0.4])) == []
    assert names(legs([0.3, 0.1])) == []
    assert names(legs([None, None])) == []
    assert names(legs([0.99, 0.6], name="Ada {}")) == []

"""#14071: the ladders with one winner in `contracts/one_number_surfaces.json` are what the server sends.

The website's test draws those cards and pages. Here the same made-up markets go through the
server's own card and page code, so the two halves cannot drift apart.
"""

import asyncio
import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.models.models import FuturesMarket, FuturesOutcome
from app.routes import feed, futures
from app.utils.futures_market_snapshot import from_plain, to_plain
from app.utils.personalization import PersonalizationContext

CONTRACT = json.loads(
    (Path(__file__).parents[2] / "contracts" / "one_number_surfaces.json").read_text()
)
NOW = datetime(2097, 3, 1, 10, 0, tzinfo=UTC)
#: What the venue quotes, in the order of the scale. The five add up to 103.5, not 100.
QUOTES = {
    2121: (0.435, 0.345, 0.175, 0.045),
    2122: (0.085, 0.195, 0.335, 0.385),
    2123: (0.43, 0.265, 0.12, 0.12, 0.1),
    2124: (0.045, 0.065, 0.235, 0.325, 0.33),
}
CARDS = {
    case["item"]["data"]["id"]: case["item"]["data"]
    for case in CONTRACT["cards"]
    if case["item"]["type"] == "futures"
}
PAGES = {case["page"]["id"]: case["page"] for case in CONTRACT["pages"]}


class _NothingStored:
    """A database with no rows."""

    async def execute(self, *_args, **_kwargs):
        return SimpleNamespace(
            all=list,
            first=lambda: None,
            scalars=lambda: SimpleNamespace(all=list, first=lambda: None),
            scalar_one_or_none=lambda: None,
        )

    def begin_nested(self):
        return nullcontext()


class _AnyDatetime(type(datetime)):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


class _Clock(datetime, metaclass=_AnyDatetime):
    """The routes read the made-up day, so no calendar date can turn these red."""

    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _made_up_day(monkeypatch):
    monkeypatch.setattr(feed, "datetime", _Clock)
    monkeypatch.setattr(futures, "datetime", _Clock)


def _market(market_id: int) -> FuturesMarket:
    card = CARDS[market_id]
    points = card["discover_card"]["threshold_points"]
    quotes = zip((point["label"] for point in points), QUOTES[market_id], strict=True)
    # Two amounts at one price keep the order of the scale.
    ranked = sorted(quotes, key=lambda quote: -quote[1])
    return FuturesMarket(
        id=market_id,
        name=card["name"],
        status="open",
        source="polymarket",
        external_id=f"made-up-{market_id}",
        category="economics",
        llm_sport_category="economics",
        mutually_exclusive=True,
        market_type="field",
        market_tier=2,
        volume_24h=250000,
        created_at=NOW - timedelta(days=30),
        updated_at=NOW,
        resolution_date=NOW + timedelta(days=300),
        outcomes=[
            FuturesOutcome(
                id=market_id * 10 + rank,
                market_id=market_id,
                name=label,
                external_id=f"made-up-{market_id}-{rank}",
                current_probability=price,
                probability_change_24h=0.0,
                rank=rank,
                last_updated=NOW,
            )
            for rank, (label, price) in enumerate(ranked, start=1)
        ],
    )


def _card_from_the_server(market: FuturesMarket) -> dict:
    items = asyncio.run(
        feed._score_futures(
            _NothingStored(),
            NOW,
            None,
            PersonalizationContext(),
            preloaded_base={
                "markets": from_plain(to_plain([market], withheld_by_market={}))
            },
            price_refresh=True,
        )
    )
    return items[0]["data"]


def _same_fields(served: list[dict], written: list[dict]) -> list[dict]:
    """The served rows, cut to the fields the table writes down."""
    assert len(served) == len(written)
    return [
        {key: row.get(key) for key in want}
        for row, want in zip(served, written, strict=True)
    ]


@pytest.mark.parametrize("market_id", QUOTES)
def test_the_card_and_the_page_in_the_table_are_the_servers(market_id):
    market, card, page = _market(market_id), CARDS[market_id], PAGES[market_id]
    sent = _card_from_the_server(market)
    drawn, form = sent["discover_card"], card["discover_card"]
    assert drawn["suggested_format"] == form["suggested_format"] == "threshold_heatmap"
    assert drawn["field_is_a_race"] is form["field_is_a_race"]
    for served, written in (
        (sent["top_outcomes"], card["top_outcomes"]),
        (drawn["threshold_points"], form["threshold_points"]),
        (drawn["distribution_outcomes"], form["distribution_outcomes"]),
        (
            futures._format_market_detail(market, [], set())["outcomes"],
            page["outcomes"],
        ),
    ):
        assert _same_fields(served, written) == written


@pytest.mark.parametrize("market_id", QUOTES)
def test_the_amounts_share_one_hundred_and_below_the_third_only_the_board_says_so(
    market_id,
):
    card = CARDS[market_id]
    board = card["discover_card"]["distribution_outcomes"]
    assert sum(row["rendered_percent"] for row in board) == 100
    assert len(card["top_outcomes"]) == 3 < len(board)
    assert not any(
        "rendered_percent" in point
        for point in card["discover_card"]["threshold_points"]
    )

"""#14025: Browse leads open markets with an option still in doubt when one exists.

When an open market holds reached steps (``is_winner=True`` / ``api_settlement``)
or non-mutually-exclusive rungs that already round to 100% (``>= 0.995``), ``browse_futures``
must not lead the card with the already-decided option while another option is still in doubt.
"""

from __future__ import annotations

import pytest

from app.routes import futures
from app.routes.futures import browse_futures
from app.utils.outcome_display import prefer_in_doubt_leader


class _FakeOutcome:
    def __init__(
        self,
        oid: int,
        name: str,
        prob: float | None,
        *,
        is_winner: bool | None = False,
        resolution_source: str | None = None,
        external_id: str | None = None,
    ) -> None:
        self.id = oid
        self.name = name
        self.external_id = external_id or f"ext-{oid}"
        self.current_probability = prob
        self.probability_change_24h = 0.0
        self.resolution_source = resolution_source
        self.current_yes_bid = None
        self.current_yes_ask = None
        self.is_winner = is_winner


class _FakeMarket:
    def __init__(
        self,
        mid: int,
        name: str,
        outcomes: list[_FakeOutcome],
        *,
        status: str = "open",
        mutually_exclusive: bool = False,
        category: str = "economics",
        source: str = "kalshi",
    ) -> None:
        self.id = mid
        self.name = name
        self.outcomes = outcomes
        self.status = status
        self.mutually_exclusive = mutually_exclusive
        self.llm_sport_category = category
        self.source = source
        self.resolution_date = None


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def unique(self):
        return self

    def all(self):
        return [(row, len(self._rows)) for row in self._rows]


class _FakeDB:
    def __init__(self, rows):
        self._rows = rows

    async def execute(self, _query):
        return _Result(self._rows)


async def _run_browse(markets, monkeypatch):
    async def _no_withheld(_db, _market):
        return set()

    monkeypatch.setattr(futures, "_withheld_price_outcome_ids", _no_withheld)
    res = await browse_futures(category=None, limit=20, offset=0, db=_FakeDB(markets))
    return res["items"]


def test_unit_ladder_with_reached_steps_leads_with_in_doubt_step():
    rows = [
        {"id": 1, "name": "↑$1.5T", "probability": 1.0, "_graded": True},
        {"id": 2, "name": "↑$1.25T", "probability": 1.0, "_graded": True},
        {"id": 3, "name": "↑$1.6T", "probability": 0.495, "_graded": False},
        {"id": 4, "name": "↑$1.75T", "probability": 0.335, "_graded": False},
        {"id": 5, "name": "↓$800B", "probability": 0.0, "_graded": False},
    ]
    out = prefer_in_doubt_leader(
        rows,
        market_is_open=True,
        mutually_exclusive=False,
        is_graded_of=lambda r: r["_graded"],
    )
    assert [r["name"] for r in out[:3]] == ["↑$1.6T", "↑$1.75T", "↑$1.5T"]


def test_unit_reached_winner_below_one_and_withheld_rows_behind_in_doubt():
    rows = [
        {"id": 1, "name": "$100.01 or above", "probability": 0.9985, "_graded": True},
        {"id": 2, "name": "$110.01 or above", "probability": 0.98, "_graded": True},
        {"id": 3, "name": "$80.01 or above", "probability": None, "_graded": False},
        {"id": 4, "name": "$115.01 or above", "probability": 0.065, "_graded": False},
    ]
    out = prefer_in_doubt_leader(
        rows,
        market_is_open=True,
        mutually_exclusive=False,
        is_graded_of=lambda r: r["_graded"],
    )
    assert [r["name"] for r in out] == [
        "$115.01 or above",
        "$100.01 or above",
        "$110.01 or above",
        "$80.01 or above",
    ]


def test_unit_ungraded_non_me_ladder_above_995_demoted_behind_in_doubt():
    rows = [
        {"id": 1, "name": "Above 2.2%", "probability": 0.995, "_graded": False},
        {"id": 2, "name": "Above 2.4%", "probability": 0.99, "_graded": False},
        {"id": 3, "name": "Above 2.6%", "probability": 0.985, "_graded": False},
        {"id": 4, "name": "Above 2.8%", "probability": 0.735, "_graded": False},
    ]
    out = prefer_in_doubt_leader(
        rows,
        market_is_open=True,
        mutually_exclusive=False,
        is_graded_of=lambda r: r["_graded"],
    )
    assert [r["name"] for r in out] == [
        "Above 2.4%",
        "Above 2.6%",
        "Above 2.8%",
        "Above 2.2%",
    ]


def test_unit_mutually_exclusive_heavy_favorite_stays_first_and_settled_keeps_winner():
    me_rows = [
        {"id": 1, "name": "0 cuts", "probability": 0.9905, "_graded": False},
        {"id": 2, "name": "1 cut", "probability": 0.012, "_graded": False},
    ]
    assert [r["name"] for r in prefer_in_doubt_leader(
        me_rows,
        market_is_open=True,
        mutually_exclusive=True,
        is_graded_of=lambda r: r["_graded"],
    )] == ["0 cuts", "1 cut"]

    settled_rows = [
        {"id": 1, "name": "Champion", "probability": 1.0, "_graded": True},
        {"id": 2, "name": "Runner Up", "probability": 0.05, "_graded": False},
    ]
    assert [r["name"] for r in prefer_in_doubt_leader(
        settled_rows,
        market_is_open=False,
        mutually_exclusive=False,
        is_graded_of=lambda r: r["_graded"],
    )] == ["Champion", "Runner Up"]


def test_unit_all_decided_and_field_outcome_interactions():
    all_decided = [
        {"id": 1, "name": "Lead 1+", "probability": 0.999, "_graded": False},
        {"id": 2, "name": "Lead 2+", "probability": 0.997, "_graded": False},
    ]
    assert [r["name"] for r in prefer_in_doubt_leader(
        all_decided,
        market_is_open=True,
        mutually_exclusive=False,
        is_graded_of=lambda r: r["_graded"],
    )] == ["Lead 1+", "Lead 2+"]

    with_other_and_named = [
        {"id": 1, "name": "Pizza Hut", "probability": 1.0, "_graded": True},
        {"id": 2, "name": "Other", "probability": 0.40, "_graded": False},
        {"id": 3, "name": "Perplexity AI", "probability": 0.30, "_graded": False},
    ]
    assert [r["name"] for r in prefer_in_doubt_leader(
        with_other_and_named,
        market_is_open=True,
        mutually_exclusive=False,
        is_graded_of=lambda r: r["_graded"],
    )] == ["Perplexity AI", "Other", "Pizza Hut"]

    only_other_in_doubt = [
        {"id": 1, "name": "Pizza Hut", "probability": 1.0, "_graded": True},
        {"id": 2, "name": "Other", "probability": 0.40, "_graded": False},
    ]
    assert [r["name"] for r in prefer_in_doubt_leader(
        only_other_in_doubt,
        market_is_open=True,
        mutually_exclusive=False,
        is_graded_of=lambda r: r["_graded"],
    )] == ["Other", "Pizza Hut"]


def test_one_winner_with_graded_winner_keeps_winner_first_while_ladder_leads_with_next_step():
    """Gotcha 43 (both directions): one-winner keeps winner first; ladder leads with next step."""
    # Exact probe from Fable's #14129 review: open ME market with graded winner at 1.0.
    me_graded_winner = [
        {"id": 1, "name": "Winner A", "probability": 1.0, "_graded": True},
        {"id": 2, "name": "Loser B", "probability": 0.004, "_graded": False},
        {"id": 3, "name": "Loser C", "probability": 0.002, "_graded": False},
    ]
    assert [
        r["name"]
        for r in prefer_in_doubt_leader(
            me_graded_winner,
            market_is_open=True,
            mutually_exclusive=True,
            is_graded_of=lambda r: r["_graded"],
        )
    ] == ["Winner A", "Loser B", "Loser C"]

    # One-winner market with ungraded option at exact 1.0 also keeps winner first.
    me_ungraded_100 = [
        {"id": 1, "name": "Winner A", "probability": 1.0, "_graded": False},
        {"id": 2, "name": "Loser B", "probability": 0.004, "_graded": False},
    ]
    assert [
        r["name"]
        for r in prefer_in_doubt_leader(
            me_ungraded_100,
            market_is_open=True,
            mutually_exclusive=True,
            is_graded_of=lambda r: r["_graded"],
        )
    ] == ["Winner A", "Loser B"]

    # Opposite direction + Fault 3 (exact 1.0 ungraded step on a ladder): leads with next step.
    ladder_exact_100 = [
        {"id": 1, "name": "Step 1", "probability": 1.0, "_graded": False},
        {"id": 2, "name": "Step 2", "probability": 0.35, "_graded": False},
    ]
    assert [
        r["name"]
        for r in prefer_in_doubt_leader(
            ladder_exact_100,
            market_is_open=True,
            mutually_exclusive=False,
            is_graded_of=lambda r: r["_graded"],
        )
    ] == ["Step 2", "Step 1"]


@pytest.mark.asyncio
async def test_browse_route_ladder_with_reached_steps_leads_with_in_doubt(monkeypatch):
    # Open ladder market with reached (is_winner=True, api_settlement) steps + in-doubt steps,
    # alongside an ungraded 100%-rounding ladder, a 98%-priced graded ladder (pins Fault 2
    # is_graded_of wiring), a 99.6% one-winner favorite (pins Fault 1 mutually_exclusive
    # wiring), a one-winner market with a graded winner, and a resolved market.
    ladder_market = _FakeMarket(
        22979752,
        "Will Anthropic's valuation hit __ by end of 2027?",
        [
            _FakeOutcome(1, "↑$1.5T", 1.0, is_winner=True, resolution_source="api_settlement"),
            _FakeOutcome(2, "↑$1.25T", 1.0, is_winner=True, resolution_source="api_settlement"),
            _FakeOutcome(3, "↑$1.6T", 0.495, is_winner=None, resolution_source=None),
            _FakeOutcome(4, "↑$1.75T", 0.335, is_winner=False, resolution_source=None),
        ],
        status="open",
        mutually_exclusive=False,
    )
    cpi_ladder = _FakeMarket(
        52756027,
        "Core inflation in June 2027 (Core CPI YoY)",
        [
            _FakeOutcome(10, "Above 2.2%", 0.995, is_winner=False, resolution_source="ungradeable_result"),
            _FakeOutcome(11, "Above 2.6%", 0.985, is_winner=False, resolution_source="ungradeable_result"),
            _FakeOutcome(12, "Above 2.8%", 0.735, is_winner=False, resolution_source="ungradeable_result"),
        ],
        status="open",
        mutually_exclusive=False,
    )
    graded_below_995_ladder = _FakeMarket(
        52756028,
        "Reached step priced at 98%",
        [
            _FakeOutcome(15, "Step reached at 98%", 0.98, is_winner=True, resolution_source="api_settlement"),
            _FakeOutcome(16, "Next step at 45%", 0.45, is_winner=None, resolution_source=None),
        ],
        status="open",
        mutually_exclusive=False,
    )
    me_market = _FakeMarket(
        109534,
        "Number of rate cuts in 2027?",
        [
            _FakeOutcome(20, "Exactly 0 cuts", 0.996, is_winner=False, resolution_source="ungradeable_result"),
            _FakeOutcome(21, "Exactly 1 cut", 0.004, is_winner=False, resolution_source="ungradeable_result"),
        ],
        status="open",
        mutually_exclusive=True,
    )
    me_graded_market = _FakeMarket(
        109535,
        "One-winner award with graded winner",
        [
            _FakeOutcome(25, "Winner A", 1.0, is_winner=True, resolution_source="api_settlement"),
            _FakeOutcome(26, "Loser B", 0.004, is_winner=False, resolution_source=None),
            _FakeOutcome(27, "Loser C", 0.002, is_winner=False, resolution_source=None),
        ],
        status="open",
        mutually_exclusive=True,
    )
    settled_market = _FakeMarket(
        999999,
        "Settled Award",
        [
            _FakeOutcome(30, "Winner", 1.0, is_winner=True, resolution_source="api_settlement"),
            _FakeOutcome(31, "Loser", 0.02, is_winner=False, resolution_source="api_settlement"),
        ],
        status="resolved",
        mutually_exclusive=False,
    )

    items = await _run_browse(
        [
            ladder_market,
            cpi_ladder,
            graded_below_995_ladder,
            me_market,
            me_graded_market,
            settled_market,
        ],
        monkeypatch,
    )
    by_id = {item["id"]: item for item in items}

    assert by_id[22979752]["top_outcomes"][0]["name"] == "↑$1.6T"
    assert by_id[22979752]["top_outcomes"][0]["probability"] == pytest.approx(0.495)

    assert by_id[52756027]["top_outcomes"][0]["name"] == "Above 2.6%"
    assert by_id[52756027]["top_outcomes"][0]["probability"] == pytest.approx(0.985)

    assert by_id[52756028]["top_outcomes"][0]["name"] == "Next step at 45%"
    assert by_id[52756028]["top_outcomes"][0]["probability"] == pytest.approx(0.45)

    assert by_id[109534]["top_outcomes"][0]["name"] == "Exactly 0 cuts"
    assert by_id[109535]["top_outcomes"][0]["name"] == "Winner A"
    assert by_id[999999]["top_outcomes"][0]["name"] == "Winner"

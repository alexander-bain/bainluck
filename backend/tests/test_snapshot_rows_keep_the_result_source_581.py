"""A collection's rows say which answers already have a result (Call 581, #14077).

A venue can settle one date of a market No while the market, its other dates and the
row's last price all stay. Then ``resolution_source`` alone says that the price is no
chance any more. The market's own page keeps it; the ordinary rows of a machinery
snapshot dropped it, so every look drawn from them printed the old price as a chance.

These tests start before the real formatter: unsaved rows, ``_format_market_detail``,
then the snapshot loader. Made-up markets.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.models import FuturesMarket, FuturesOutcome
from app.utils.container_machinery import _load_snapshot_from_db

NOW = datetime(2031, 1, 8, 18, 0, tzinfo=timezone.utc)
STALLS = ("Birch Market", "Harbor Market", "Mill Market")
DAYS = {"January 31": 0.06, "February 28": 0.08, "March 31": 0.18}

DEFINITION = {
    "slug": "machinery-stalls",
    "category": "culture",
    "rule": {
        "sections": [
            {
                "key": "stalls",
                "atom_query": {
                    "kind": "markets",
                    "any_tokens": ["opens by"],
                    "shape": "any",
                    "min_items": 3,
                    "max_items": 3,
                    "max_outcomes": 3,
                },
            }
        ]
    },
}


def _markets(
    settled: tuple[int, int] | None = None, **result: Any
) -> list[FuturesMarket]:
    """Three open markets with three dates each. ``settled`` names the one with ``result``."""
    markets = []
    for n, stall in enumerate(STALLS):
        outcomes = [
            FuturesOutcome(
                id=(n + 1) * 100 + d,
                name=day,
                current_probability=Decimal(str(chance)),
                last_updated=NOW - timedelta(minutes=5),
                is_winner=False,
                resolution_source=None,
            )
            for d, (day, chance) in enumerate(DAYS.items())
        ]
        if settled is not None and settled[0] == n:
            for key, value in result.items():
                setattr(outcomes[settled[1]], key, value)
        markets.append(
            FuturesMarket(
                id=n + 1,
                name=f"{stall} opens by...?",
                status="open",
                source="kalshi",
                external_id=f"KXSTALL-{n}",
                market_type="threshold",
                mutually_exclusive=False,
                volume=1_000 * (n + 1),
                llm_sport_category="culture",
                resolution_date=NOW + timedelta(days=90),
                created_at=NOW - timedelta(days=30),
                updated_at=NOW,
                outcomes=outcomes,
            )
        )
    return markets


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def unique(self) -> _Rows:
        return self

    def scalars(self) -> _Rows:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)


async def _snapshot(
    monkeypatch: pytest.MonkeyPatch, markets: list[FuturesMarket]
) -> dict[int, dict]:
    """Every outcome row of the snapshot, by id."""

    class _Session:
        """First the light search over open markets, then the chosen ones in full."""

        async def execute(self, stmt: Any, *_a: Any, **_k: Any) -> _Rows:
            sql = str(stmt.compile(dialect=postgresql.dialect())).lower()
            if "from futures_markets" not in sql:
                return _Rows([])
            if "futures_markets.source" in sql.split("from futures_markets")[0]:
                return _Rows(markets)
            return _Rows([(m.id, m.name, m.volume) for m in markets])

    async def _nothing(*_a: Any, **_k: Any) -> dict:
        return {}

    async def _fresh(*_a: Any, **_k: Any) -> datetime:
        return NOW

    async def _no_title(*_a: Any, **_k: Any) -> SimpleNamespace:
        return SimpleNamespace(reason="not_a_title_question")

    routes = "app.routes.futures."
    monkeypatch.setattr(routes + "withheld_price_outcome_ids_for_markets", _nothing)
    monkeypatch.setattr(routes + "out_legs_by_market", _nothing)
    monkeypatch.setattr(routes + "_fleet_newest_observation", _fresh)
    monkeypatch.setattr(routes + "_resolve_verified_title", _no_title)
    monkeypatch.setattr(
        routes + "_apply_verified_title_to_detail", lambda *_a, **_k: None
    )
    snap = await _load_snapshot_from_db(_Session(), DEFINITION, NOW)
    assert [m["id"] for m in snap["markets"]] and len(snap["markets"]) == 3
    return {o["id"]: o for m in snap["markets"] for o in m["top_outcomes"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("day", range(3))
@pytest.mark.parametrize("market", range(3))
async def test_a_date_settled_no_with_its_last_price_says_so(
    monkeypatch: pytest.MonkeyPatch, market: int, day: int
) -> None:
    open_rows = await _snapshot(monkeypatch, _markets())
    rows = await _snapshot(
        monkeypatch, _markets((market, day), resolution_source="api_settlement")
    )
    settled = (market + 1) * 100 + day
    says = {"is_winner": False, "resolution_source": "api_settlement"}
    assert rows[settled] == {**open_rows[settled], **says}
    assert rows[settled]["probability"] == pytest.approx(list(DAYS.values())[day])
    # The other eight are the rows they were, without the field.
    del rows[settled], open_rows[settled]
    assert rows == open_rows and not any(
        "resolution_source" in r for r in rows.values()
    )


@pytest.mark.asyncio
async def test_a_grade_that_was_taken_back_is_passed_on_as_what_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It is no result, and the reader of the row decides that, not this loader."""
    rows = await _snapshot(
        monkeypatch,
        _markets((1, 1), resolution_source="ungradeable_result", is_winner=None),
    )
    assert rows[201]["resolution_source"] == "ungradeable_result"


@pytest.mark.asyncio
async def test_the_stored_row_answers_when_the_page_leaves_the_field_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.routes import futures

    real = futures._format_market_detail

    def _without_the_field(*args: Any, **kwargs: Any) -> dict[str, Any]:
        detail = real(*args, **kwargs)
        for row in detail["outcomes"]:
            row.pop("resolution_source", None)
        return detail

    monkeypatch.setattr(futures, "_format_market_detail", _without_the_field)
    rows = await _snapshot(
        monkeypatch, _markets((2, 0), resolution_source="api_settlement")
    )
    assert rows[300]["resolution_source"] == "api_settlement"
    assert [i for i, r in rows.items() if "resolution_source" in r] == [300]

"""The "Moving now" endpoint without a database (#9878): the cache, the refusal
to answer in part, which outcomes are read, and that the measuring half stays pure.
"""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.routes import market_moves


class FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.fail_writes = False

    def get(self, key: str) -> str | None:
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value: str) -> None:
        if self.fail_writes:
            raise RuntimeError("redis is read-only")
        self.store[key] = value
        self.ttl[key] = ttl


def _payload(count: int = 8) -> dict[str, Any]:
    return {
        "storylines": [
            {"key": f"k{i}", "lead": {"title": f"T{i}"}} for i in range(count)
        ],
        "generated_at": "2026-07-01T18:00:00+00:00",
        "considered": {"markets": count, "outcomes": count, "moves": count},
    }


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    redis = FakeRedis()
    builder = AsyncMock(return_value=_payload())
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda: redis)
    monkeypatch.setattr(market_moves, "build_breaking_ripples", builder)
    return SimpleNamespace(redis=redis, builder=builder)


@pytest.mark.asyncio
class TestTheEndpoint:
    async def test_it_builds_once_then_answers_from_the_cache(
        self, wired: SimpleNamespace
    ) -> None:
        first = await market_moves.get_breaking_ripples(db=object(), limit=3)
        second = await market_moves.get_breaking_ripples(db=object(), limit=5)
        assert [s["key"] for s in first["storylines"]] == ["k0", "k1", "k2"]
        assert len(second["storylines"]) == 5
        assert wired.builder.await_count == 1
        assert wired.redis.ttl[market_moves.RIPPLES_CACHE_KEY] == 120
        # One key holds the whole answer, whatever limit the first reader asked for.
        assert (
            len(
                json.loads(wired.redis.store[market_moves.RIPPLES_CACHE_KEY])[
                    "storylines"
                ]
            )
            == 8
        )

    @pytest.mark.parametrize(
        ("asked", "served"), [(0, 1), (-4, 1), (1, 1), (12, 8), (999, 8)]
    )
    async def test_the_limit_is_clamped_not_refused(
        self, wired: SimpleNamespace, asked: int, served: int
    ) -> None:
        answer = await market_moves.get_breaking_ripples(db=object(), limit=asked)
        assert len(answer["storylines"]) == served

    async def test_an_oversized_entry_is_cut_to_the_most_a_reader_may_ask_for(
        self, wired: SimpleNamespace
    ) -> None:
        wired.builder.return_value = _payload(15)
        answer = await market_moves.get_breaking_ripples(db=object(), limit=999)
        assert len(answer["storylines"]) == market_moves.RIPPLES_MAX_STORYLINES == 12

    async def test_redis_down_still_answers(
        self, wired: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _down() -> None:
            raise ConnectionError("no redis")

        monkeypatch.setattr("app.tasks.redis_state.get_redis_client", _down)
        for _ in range(2):
            answer = await market_moves.get_breaking_ripples(db=object(), limit=2)
            assert len(answer["storylines"]) == 2
        assert wired.builder.await_count == 2

    async def test_a_failed_cache_write_still_answers(
        self, wired: SimpleNamespace
    ) -> None:
        wired.redis.fail_writes = True
        answer = await market_moves.get_breaking_ripples(db=object(), limit=2)
        assert len(answer["storylines"]) == 2

    @pytest.mark.parametrize(
        "garbage",
        [
            "not json",
            "[1, 2]",
            '"text"',
            "null",
            "{}",
            '{"considered": {"moves": 3}}',
            '{"storylines": null}',
            '{"storylines": "none"}',
        ],
    )
    async def test_a_damaged_cache_entry_is_rebuilt(
        self, wired: SimpleNamespace, garbage: str
    ) -> None:
        wired.redis.store[market_moves.RIPPLES_CACHE_KEY] = garbage
        answer = await market_moves.get_breaking_ripples(db=object(), limit=2)
        assert len(answer["storylines"]) == 2
        assert wired.builder.await_count == 1

    async def test_a_read_that_could_not_finish_is_an_error_not_an_empty_list(
        self, wired: SimpleNamespace
    ) -> None:
        wired.builder.side_effect = market_moves.RipplesUnavailable("too many rows")
        with pytest.raises(HTTPException) as caught:
            await market_moves.get_breaking_ripples(db=object(), limit=2)
        assert caught.value.status_code == 503
        assert wired.redis.store == {}

    async def test_an_honest_empty_answer_is_cached_too(
        self, wired: SimpleNamespace
    ) -> None:
        wired.builder.return_value = _payload(0)
        for _ in range(2):
            answer = await market_moves.get_breaking_ripples(db=object(), limit=6)
            assert answer["storylines"] == []
        assert wired.builder.await_count == 1


def _row(**changes: Any) -> SimpleNamespace:
    fields: dict[str, Any] = {
        "id": 1,
        "market_id": 1,
        "name": "Yes",
        "probability_change_24h": 0.1,
        "is_winner": False,
        "market_name": "Will the bill pass this year?",
        "llm_sport_category": "politics",
    }
    fields.update(changes)
    return SimpleNamespace(**fields)


class TestWhichOutcomesAreRead:
    def test_only_the_yes_side_of_a_yes_or_no_market(self) -> None:
        rows = [_row(id=2, name="No"), _row(id=1, name="Yes")]
        assert [
            (r.id, binary) for r, binary in market_moves._ripple_candidates(rows)
        ] == [(1, True)]

    def test_a_single_outcome_is_read_as_yes_or_no(self) -> None:
        ((row, binary),) = market_moves._ripple_candidates([_row(name="Thunder")])
        assert (row.name, binary) == ("Thunder", True)

    def test_a_field_gives_its_two_biggest_stored_movers(self) -> None:
        rows = [
            _row(
                id=i,
                name=name,
                probability_change_24h=change,
                market_name="NBA Champion",
            )
            for i, (name, change) in enumerate(
                [
                    ("Thunder", 0.2),
                    ("Celtics", -0.3),
                    ("Nuggets", 0.05),
                    ("Knicks", None),
                ],
                start=1,
            )
        ]
        picked = market_moves._ripple_candidates(rows)
        assert [(r.name, binary) for r, binary in picked] == [
            ("Celtics", False),
            ("Thunder", False),
        ]

    def test_a_market_with_a_result_is_not_read(self) -> None:
        rows = [
            _row(id=1, name="Thunder", market_name="NBA Champion"),
            _row(id=2, name="Celtics", market_name="NBA Champion", is_winner=True),
        ]
        assert market_moves._ripple_candidates(rows) == []

    @pytest.mark.parametrize(
        ("title", "category"),
        [
            ("Lakers vs. Celtics", "basketball"),
            ("Bitcoin above $120,000 by Friday?", "crypto"),
            ("When will Starship land on Mars?", "tech"),
            ("School Board District 3 Election", "politics"),
        ],
    )
    def test_shapes_discover_already_refuses_are_not_read(
        self, title: str, category: str
    ) -> None:
        rows = [_row(market_name=title, llm_sport_category=category)]
        assert market_moves._ripple_candidates(rows) == []

    @pytest.mark.parametrize(
        ("name", "generic"),
        [
            ("Yes", True),
            ("no", True),
            ("Over 220.5", True),
            ("Under", True),
            ("Other", True),
            ("Draw", True),
            ("25 or more", True),
            ("$100k+", True),
            ("<3%", True),
            ("Thunder", False),
            ("Jordan Rivers", False),
            ("Nolan Rivers", False),
            ("Overton", False),
            ("Yesenia Park", False),
        ],
    )
    def test_which_outcome_names_name_someone(self, name: str, generic: bool) -> None:
        assert bool(market_moves._GENERIC_OUTCOME_RE.search(name)) is generic

    @pytest.mark.parametrize(
        ("title", "outcome", "resolution_date"),
        [
            ("Shipping targeted in Hormuz on December 19, 2026?", "Yes", None),
            ("Will the bill pass by Dec 15, 2026?", "Yes", None),
            ("Shutdown before December 20, 2026?", "Yes", None),
            ("Ceasefire in November 2026?", "Yes", None),
            ("Event on 2026-12-19?", "Yes", None),
            (
                "Still open title past resolution date?",
                "Yes",
                datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            ),
        ],
    )
    def test_past_dated_and_resolved_markets_are_not_read(
        self, title: str, outcome: str, resolution_date: datetime | None
    ) -> None:
        now = datetime(2026, 12, 23, 13, 0, tzinfo=UTC)
        rows = [
            _row(
                market_name=title,
                name=outcome,
                resolution_date=resolution_date,
            )
        ]
        assert market_moves._ripple_candidates(rows, now=now) == []

    @pytest.mark.parametrize(
        ("title", "outcome"),
        [
            ("Shipping targeted in Hormuz on December 23, 2026?", "Yes"),
            (
                "Who will be named in newly released Epstein files by March 31, 2027?",
                "Noam Chomsky",
            ),
            ("Who will leave Trump Administration before 2028?", "Dan Scavino"),
            ("Will 2027 turnout beat November 5, 2024?", "Yes"),
            ("Higher than since January 15, 2026?", "Yes"),
            ('Will "something..." happen next year?', "Yes"),
        ],
    )
    def test_active_future_and_comparison_dated_markets_are_kept(
        self, title: str, outcome: str
    ) -> None:
        now = datetime(2026, 12, 23, 13, 0, tzinfo=UTC)
        rows = [_row(market_name=title, name=outcome)]
        assert len(market_moves._ripple_candidates(rows, now=now)) == 1

    @pytest.mark.parametrize(
        ("title", "outcome"),
        [
            (
                'KOSPI higher than at President Lee\'s "buy" call on...?',
                "June 30, 2027",
            ),
            ("Next Claude Haiku (4.6+) released on...?", "Yes"),
            ("Saudi Oil Pipeline restarts by...?", "Yes"),
            ("Ceasefire agreement before…?", "Yes"),
            ("Rate cut in...?", "Yes"),
            ("Next milestone...?", "Q2 2027"),
        ],
    )
    def test_ellipsis_date_ladders_are_not_read(self, title: str, outcome: str) -> None:
        now = datetime(2026, 12, 23, 13, 0, tzinfo=UTC)
        rows = [_row(market_name=title, name=outcome)]
        assert market_moves._ripple_candidates(rows, now=now) == []


class TestItStaysCheapAndPure:
    def test_the_route_is_mounted_beside_the_existing_one(self) -> None:
        assert [route.path for route in market_moves.router.routes] == ["", "/ripples"]

    def test_the_measuring_half_imports_only_the_standard_library(self) -> None:
        source = (
            Path(market_moves.__file__).resolve().parents[1]
            / "utils"
            / "market_shock_detector.py"
        ).read_text(encoding="utf-8")
        imported: set[str] = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        assert imported == {
            "__future__",
            "collections",
            "dataclasses",
            "datetime",
            "decimal",
            "enum",
            "hashlib",
            "math",
            "typing",
        }

    def test_the_reads_are_bounded(self) -> None:
        sql = str(market_moves._RIPPLE_READINGS_SQL)
        assert "LIMIT :cap" in sql
        assert sql.count("ANY(CAST(:ids AS integer[]))") == 2
        assert "captured_at >= :since" in sql and "captured_at < :since" in sql
        assert (
            market_moves._RIPPLE_POOL_MARKETS * market_moves._RIPPLE_OUTCOMES_PER_MARKET
            <= 120
        )

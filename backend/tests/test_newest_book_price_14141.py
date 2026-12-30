"""One game's newest sportsbook price never walks the whole table (#14141).

The plan itself is held on a real database, in
``tests/integration/test_history_since_start_pushdown_13606_pg.py``.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.models.models import Base, OddsSnapshot
from app.utils.newest_book_price import newest_book_price_query, newest_book_rows_query

APP = pathlib.Path(__file__).resolve().parents[1] / "app"
T0 = datetime(2020, 5, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[Base.metadata.tables["odds_snapshots"]])
    with Session(engine) as session:
        session.add_all(
            OddsSnapshot(
                id=row_id,
                event_id=event_id,
                bookmaker=book,
                home_win_probability=price,
                captured_at=T0 + timedelta(minutes=minute),
                reading_count=1,
            )
            for row_id, event_id, book, price, minute in (
                (1, 7, "book_a", 0.40, 0),
                (2, 7, "book_b", 0.45, 10),
                (3, 7, "book_a", None, 20),  # newest of all, and holds no chance
                (4, 8, "book_a", 0.90, 30),  # another game, newer still
                (5, 9, "book_a", None, 40),  # a game with rows and no chance on any
            )
        )
        session.commit()
        yield session
    engine.dispose()


def test_it_answers_with_the_newest_row_that_holds_a_chance(db):
    def price(event_id: int):
        found = db.execute(newest_book_price_query(event_id)).scalar_one_or_none()
        return None if found is None else float(found)

    assert price(7) == 0.45
    assert price(8) == 0.90
    assert price(9) is None  # no price is no price, never another game's
    assert price(999) is None
    rows = db.execute(newest_book_rows_query(7, limit=2)).scalars().all()
    assert [row.id for row in rows] == [3, 2]


@pytest.mark.parametrize(
    "query", [newest_book_price_query(7), newest_book_rows_query(7, limit=10)]
)
def test_the_games_rows_are_read_first_and_only_then_cut_to_the_newest(query):
    sql = " ".join(str(query.compile(dialect=postgresql.dialect())).split())
    assert "AS MATERIALIZED (SELECT" in sql
    rows_of_the_game = sql.split("AS MATERIALIZED (", 1)[1].split(")", 1)[0]
    assert "FROM odds_snapshots WHERE odds_snapshots.event_id" in rows_of_the_game
    assert "LIMIT" not in rows_of_the_game
    assert "ORDER BY" not in rows_of_the_game


def _asks_one_game_for_its_newest_row(call: ast.Call) -> bool:
    """``select(..OddsSnapshot..).where(event only)...order_by(captured_at.desc())...limit()``."""
    parts: dict[str, str] = {}
    node: ast.AST = call
    while isinstance(node, ast.Call):
        name = getattr(node.func, "attr", None) or getattr(node.func, "id", "")
        parts[name] = parts.get(name, "") + " ".join(
            ast.unparse(arg) for arg in node.args
        )
        node = getattr(node.func, "value", None)
    where = parts.get("where", "")
    return (
        "limit" in parts
        and "OddsSnapshot" in parts.get("select", "")
        and "FuturesOddsSnapshot" not in parts.get("select", "")
        and "OddsSnapshot.captured_at.desc()" in parts.get("order_by", "")
        and "OddsSnapshot.event_id" in where
        and "OddsSnapshot.bookmaker" not in where
    )


def test_no_other_code_asks_the_way_that_walked_the_table():
    old_shape = ast.parse(
        "select(OddsSnapshot.home_win_probability).where(OddsSnapshot.event_id == event_id)"
        ".order_by(OddsSnapshot.captured_at.desc()).limit(1)",
        mode="eval",
    ).body
    assert _asks_one_game_for_its_newest_row(old_shape)

    found = [
        f"{path.relative_to(APP)}:{node.lineno}"
        for path in APP.rglob("*.py")
        if "OddsSnapshot.captured_at.desc()"
        in (source := path.read_text(encoding="utf-8"))
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and _asks_one_game_for_its_newest_row(node)
    ]
    assert found == []

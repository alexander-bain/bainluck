"""#2782: a migration that changes ``futures_markets`` and another table takes it FIRST.

On 2026-09-03 a migration changed ``market_match_receipts``, then asked for
``futures_markets``. The matcher holds ``futures_markets`` for a whole pass and reads the
receipts after it: each side held what the other waited for, and four releases in a row
failed. A migration that takes ``futures_markets`` first waits outside, holding nothing.

This reads the ORDER of the statements in ``upgrade()``. A table the same migration creates
does not count: nobody else can hold it.
"""

import ast
import re
from pathlib import Path

import pytest

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"
HOT = "futures_markets"

#: These six ran before the rule. A migration that has run is never edited, and a new one
#: does not belong here: put its ``futures_markets`` statements first instead.
RAN_BEFORE_THE_RULE = {
    "a7b8c9d0e1f2_add_pg_trgm.py",
    "add_llm_metadata_fields.py",
    "add_perf_indexes.py",
    "add_prediction_challenges.py",
    "anchors_and_captures.py",
    "link_loss_receipts.py",
}

#: Where each ``op.`` call names the table it locks: (position, keyword).
TABLE_ARGUMENT = {
    "add_column": (0, "table_name"),
    "drop_column": (0, "table_name"),
    "alter_column": (0, "table_name"),
    "drop_table": (0, "table_name"),
    "batch_alter_table": (0, "table_name"),
    "create_index": (1, "table_name"),
    "create_unique_constraint": (1, "table_name"),
    "create_check_constraint": (1, "table_name"),
    "create_foreign_key": (1, "source_table"),
    "drop_constraint": (1, "table_name"),
    "drop_index": (1, "table_name"),
}
SQL_LOCK = re.compile(
    r"\b(?:ALTER\s+TABLE|LOCK\s+(?:TABLE)?|TRUNCATE(?:\s+TABLE)?|DROP\s+TABLE|UPDATE|DELETE\s+FROM"
    r"|CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?\w+\s+ON"
    r"|CREATE\s+(?:OR\s+REPLACE\s+)?TRIGGER\s+.*?\sON)"
    r"\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?(?:public\.)?\"?(\w+)",
    re.IGNORECASE | re.DOTALL,
)


def _text(node) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def locked_tables(source: str) -> list[str]:
    """Tables that exist already and that ``upgrade()`` locks, in the order it asks."""
    upgrade = next(
        n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "upgrade"
    )
    calls = [
        n
        for n in ast.walk(upgrade)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    ]
    asked: list[str | None] = []
    created: set[str | None] = set()
    for call in sorted(calls, key=lambda c: (c.lineno, c.col_offset)):
        name, args = call.func.attr, call.args
        words = {k.arg: k.value for k in call.keywords}
        if name == "create_table":
            created.add(_text(args[0]))
        elif name in ("ForeignKey", "ForeignKeyConstraint"):
            # A new table's foreign key locks the table it points at.
            for node in args[:1] if name == "ForeignKey" else ast.walk(args[1]):
                if _text(node):
                    asked.append(_text(node).split(".")[0])
        elif name in TABLE_ARGUMENT:
            at, word = TABLE_ARGUMENT[name]
            asked.append(_text(args[at]) if len(args) > at else _text(words.get(word)))
            if name == "create_foreign_key" and len(args) > 2:
                asked.append(_text(args[2]))
        elif name == "execute":
            sql = " ".join(filter(None, map(_text, ast.walk(call))))
            asked += [table.lower() for table in SQL_LOCK.findall(sql)]
    return [t for t in dict.fromkeys(asked) if t and t not in created]


def takes_another_table_first(source: str) -> bool:
    tables = locked_tables(source)
    return HOT in tables and tables[0] != HOT


def test_every_new_migration_asks_for_the_markets_table_first():
    files = sorted(VERSIONS.glob("*.py"))
    assert len(files) > 100, "the migrations were not found"
    late = {f.name for f in files if takes_another_table_first(f.read_text(encoding="utf-8"))}
    assert late - RAN_BEFORE_THE_RULE == set(), (
        f"these change another table before {HOT}: move the {HOT} statements to the top of "
        "upgrade(), or a deploy can deadlock with the matcher (#2782)"
    )
    # The list only shrinks, and it proves the reader still sees the case it is about.
    assert late == RAN_BEFORE_THE_RULE


def _migration(*lines: str) -> str:
    return "def upgrade():\n" + "".join(f"    {line}\n" for line in lines)


RECEIPT = 'op.add_column("market_match_receipts", sa.Column("actor", sa.String()))'
MARKET = 'op.add_column("futures_markets", sa.Column("settled_at", sa.DateTime()))'
NOTES = 'op.create_table("notes", sa.Column("id", sa.Integer()))'
NOTES_OF_MARKETS = 'op.create_table("notes", sa.Column("m", sa.ForeignKey("futures_markets.id")))'


@pytest.mark.parametrize(
    ("lines", "late"),
    [
        ((RECEIPT, MARKET), True),
        ((MARKET, RECEIPT), False),
        ((MARKET,), False),
        ((RECEIPT, 'op.add_column("events", sa.Column("a", sa.Integer()))'), False),
        ((RECEIPT, 'op.create_index("ix_a", "futures_markets", ["a"])'), True),
        ((RECEIPT, 'op.create_index("ix_a", table_name="futures_markets", columns=["a"])'), True),
        ((RECEIPT, 'op.execute("ALTER TABLE futures_markets ADD COLUMN a int")'), True),
        ((RECEIPT, 'op.execute(sa.text("UPDATE futures_markets SET a = 1"))'), True),
        (('op.execute("CREATE INDEX IF NOT EXISTS ix_a ON events (a)")', MARKET), True),
        # A new table of its own holds nobody up, and its foreign key is a lock like any other.
        ((NOTES, MARKET), False),
        ((NOTES, 'op.create_index("ix_n", "notes", ["id"])', MARKET), False),
        ((RECEIPT, NOTES_OF_MARKETS), True),
    ],
)
def test_the_order_is_read_from_the_statements(lines, late):
    assert takes_another_table_first(_migration(*lines)) is late

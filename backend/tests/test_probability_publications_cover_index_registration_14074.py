"""#14074 / Decision 813: `ix_probability_publications_event_rev_cover` is DECLARED in
the model and BUILT only out-of-band via detached `CREATE INDEX CONCURRENTLY`.

`probability_publications` (~6.94 M rows / 12 GB total) cannot take an Alembic
index build during Heroku's release phase (gotcha #31). Declaring
`ix_probability_publications_event_rev_cover` on `ProbabilityPublication` ensures
future `--autogenerate` revisions never propose dropping the live index.
"""

from __future__ import annotations

import ast
from pathlib import Path

from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.schema import CreateIndex

from app.models.models import ProbabilityPublication

INDEX_NAME = "ix_probability_publications_event_rev_cover"
BUILT_INDEXDEF = (
    "CREATE INDEX ix_probability_publications_event_rev_cover "
    "ON public.probability_publications USING btree (event_id, rev) "
    "INCLUDE (recorded_at, blend_probability)"
)
EXPECTED_PG_DDL = (
    "CREATE INDEX ix_probability_publications_event_rev_cover "
    "ON probability_publications (event_id, rev) "
    "INCLUDE (recorded_at, blend_probability)"
)

BACKEND = Path(__file__).resolve().parents[1]
RUNBOOK = (
    BACKEND.parent
    / "artifacts"
    / "speed-index-14074"
    / "RUNBOOK-ix_probability_publications_event_rev_cover.md"
)


def _the_index():
    matches = [
        i for i in ProbabilityPublication.__table__.indexes if i.name == INDEX_NAME
    ]
    assert len(matches) == 1, (
        f"{INDEX_NAME} must be declared once on ProbabilityPublication; found {len(matches)}"
    )
    return matches[0]


def _squash(sql: str) -> str:
    return " ".join(sql.split())


def test_the_declared_index_is_the_built_definition() -> None:
    idx = _the_index()
    assert [c.name for c in idx.columns] == ["event_id", "rev"]
    assert idx.unique is False
    assert list(idx.dialect_options["postgresql"]["include"]) == [
        "recorded_at",
        "blend_probability",
    ]
    assert idx.dialect_options["postgresql"]["where"] is None
    assert idx.dialect_options["postgresql"]["using"] in (False, None, "btree")


def test_the_compiled_postgres_ddl_is_the_runbook_statement() -> None:
    ddl = _squash(str(CreateIndex(_the_index()).compile(dialect=postgresql.dialect())))
    assert ddl == EXPECTED_PG_DDL
    assert BUILT_INDEXDEF.replace("public.", "").replace(" USING btree", "") == ddl
    runbook = _squash(RUNBOOK.read_text(encoding="utf-8"))
    expected_with_concurrently = EXPECTED_PG_DDL.replace(
        "CREATE INDEX ", "CREATE INDEX CONCURRENTLY IF NOT EXISTS ", 1
    )
    assert expected_with_concurrently in runbook


def test_sqlite_declaration_compiles_cleanly() -> None:
    ddl = _squash(str(CreateIndex(_the_index()).compile(dialect=sqlite.dialect())))
    assert ddl == (
        "CREATE INDEX ix_probability_publications_event_rev_cover "
        "ON probability_publications (event_id, rev)"
    )


def _executed_strings(src: str) -> list[str]:
    tree = ast.parse(src)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                docstrings.add(id(first.value))
    return [
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and id(n) not in docstrings
    ]


def test_no_migration_builds_it() -> None:
    versions = BACKEND / "alembic" / "versions"
    files = sorted(versions.glob("*.py"))
    assert files, f"no migrations found under {versions}"
    offenders = [
        p.name
        for p in files
        if any(
            INDEX_NAME in s for s in _executed_strings(p.read_text(encoding="utf-8"))
        )
    ]
    assert offenders == [], (
        f"{INDEX_NAME} must NOT be executed inside an Alembic migration: {offenders}"
    )

"""#13903, step 2 — one entity per reference: UNIQUE on entities (kind, external_ref).

The catalog loader (#16708) writes ``INSERT … ON CONFLICT (kind, external_ref)
WHERE external_ref IS NOT NULL DO NOTHING``. Postgres refuses that statement
until a matching unique index exists, which is what keeps a real load from
running before this migration, and what makes the load safe to run twice after.

These tests need no database. They pin:

* the migration's shape: one table, one lock taken first, the pre-check before
  the build, a readable refusal when two rows share a reference, no
  ``CONCURRENTLY`` (gotcha #31), a revision id Alembic can store (gotcha #1);
* that the model declares the SAME index, so ``--autogenerate`` never drops it;
* that the loader's conflict target is exactly this index, so the two cannot
  drift apart.

The real-database behaviour (the refusal on duplicates, the build, a second
insert of the same pair being refused) was run against a private Postgres and
is recorded in the pull request; a real-database test in CI needs a workflow
edit and is not part of this change.
"""

import importlib.util
import pathlib
import re

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from app.models.models import Entity
from app.services import entity_registry as er

BACKEND = pathlib.Path(__file__).resolve().parents[1]
MIGRATION = BACKEND / "alembic" / "versions" / "uq_entity_kind_ref_13903.py"
INDEX = "uq_entities_kind_external_ref"


def load_migration():
    spec = importlib.util.spec_from_file_location("uq_entity_kind_ref_13903", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def script_directory():
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    return ScriptDirectory.from_config(config)


class Answer:
    def __init__(self, scalar=None, rows=()):
        self._scalar, self._rows = scalar, list(rows)

    def scalar(self):
        return self._scalar

    def all(self):
        return self._rows


class FakeBind:
    def __init__(self, shared, sample=()):
        self.shared, self.sample, self.asked = shared, sample, []

    def execute(self, statement):
        self.asked.append(" ".join(str(statement).split()))
        if "SELECT count(*)" in self.asked[-1]:
            return Answer(scalar=self.shared)
        return Answer(rows=self.sample)


class FakeOp:
    """Records what the migration asks Alembic to do, in order."""

    def __init__(self, shared=0, sample=()):
        self.bind, self.calls = FakeBind(shared, sample), []

    def execute(self, sql):
        self.calls.append(("execute", " ".join(str(sql).split())))

    def get_bind(self):
        self.calls.append(("get_bind",))
        return self.bind

    def create_index(self, name, table, columns, **kw):
        self.calls.append(("create_index", name, table, list(columns), kw))

    def drop_index(self, name, **kw):
        self.calls.append(("drop_index", name, kw))


@pytest.fixture
def migration(monkeypatch):
    module = load_migration()

    def run(direction="upgrade", shared=0, sample=()):
        op = FakeOp(shared, sample)
        monkeypatch.setattr(module, "op", op)
        getattr(module, direction)()
        return op

    module.run = run
    return module


class TestTheRevision:
    def test_alembic_can_store_the_revision_id(self):
        module = load_migration()
        # gotcha #1: alembic_version.version_num is VARCHAR(32)
        assert module.revision == "uq_entity_kind_ref_13903" and len(module.revision) <= 32
        assert MIGRATION.stem == module.revision

    def test_it_is_in_the_graph_on_the_way_to_the_single_head(self):
        script, module = script_directory(), load_migration()
        heads = script.get_heads()
        assert len(heads) == 1
        lineage = [r.revision for r in script.walk_revisions("base", heads[0])]
        assert module.revision in lineage
        assert module.down_revision in lineage
        assert script.get_revision(module.revision).down_revision == module.down_revision

    def test_it_touches_exactly_one_table(self, migration):
        op = migration.run("upgrade")
        tables = {c[2] for c in op.calls if c[0] == "create_index"}
        locked = {
            m.group(1)
            for c in op.calls
            if c[0] == "execute"
            for m in [re.search(r"LOCK TABLE (\w+)", c[1])]
            if m
        }
        asked = {t for q in op.bind.asked for t in re.findall(r"FROM (\w+)", q) if t != "("}
        assert tables == locked == {"entities"} and asked <= {"entities"}
        assert migration.TABLE_NAME == "entities" and migration.INDEX_NAME == INDEX


class TestUpgrade:
    def test_the_lock_comes_first_then_the_question_then_the_build(self, migration):
        op = migration.run("upgrade")
        kinds = [c[0] for c in op.calls]
        assert kinds == ["execute", "execute", "get_bind", "create_index"]
        assert op.calls[0][1].startswith("SET LOCAL lock_timeout = '")
        # SHARE is what CREATE INDEX itself takes: writers wait, name look-ups do not
        assert op.calls[1][1] == "LOCK TABLE entities IN SHARE MODE"
        assert len(op.bind.asked) == 1 and "HAVING count(*) > 1" in op.bind.asked[0]

    def test_the_index_is_unique_partial_and_over_kind_then_ref(self, migration):
        _, name, table, columns, kw = migration.run("upgrade").calls[-1]
        assert (name, table, columns) == (INDEX, "entities", ["kind", "external_ref"])
        assert kw["unique"] is True
        assert str(kw["postgresql_where"]) == "external_ref IS NOT NULL"
        assert set(kw) == {"unique", "postgresql_where"}

    def test_nothing_is_built_concurrently(self, migration):
        # gotcha #31: a concurrent build cannot run in the migration's transaction
        op = migration.run("upgrade")
        assert "postgresql_concurrently" not in op.calls[-1][4]
        assert not any("CONCURRENTLY" in str(c).upper() for c in op.calls)

    def test_the_lock_timeout_is_the_shared_budget(self, migration, monkeypatch):
        from app.utils.migration_lock_budget import resolve_settings

        monkeypatch.setenv("ALEMBIC_LOCK_TIMEOUT_MS", "7000")
        expected = resolve_settings({"ALEMBIC_LOCK_TIMEOUT_MS": "7000"}).lock_timeout_ms
        assert migration.run("upgrade").calls[0][1] == f"SET LOCAL lock_timeout = '{expected}ms'"

    def test_two_rows_sharing_a_reference_stop_it_with_a_readable_reason(self, migration):
        sample = [("person", "person:golf:tomas varga", 3), ("person", "wikidata:Q42", 2)]
        with pytest.raises(RuntimeError) as refusal:
            migration.run("upgrade", shared=2, sample=sample)
        text = str(refusal.value)
        assert "2 (kind, external_ref) pair(s)" in text
        assert "person person:golf:tomas varga (3 rows)" in text and "wikidata:Q42 (2 rows)" in text
        assert "canonicalize_entities" in text  # the remedy is named, not only the fault

    def test_a_refusal_builds_nothing(self, migration, monkeypatch):
        module = migration
        op = FakeOp(shared=1, sample=[("team", "x", 2)])
        monkeypatch.setattr(module, "op", op)
        with pytest.raises(RuntimeError):
            module.upgrade()
        assert not any(c[0] == "create_index" for c in op.calls)

    def test_the_question_it_asks_is_the_read_to_run_before_merging(self):
        module = load_migration()
        count = " ".join(str(module.SHARED_COUNT_SQL).split())
        assert count == (
            "SELECT count(*) FROM ( SELECT kind, external_ref FROM entities "
            "WHERE external_ref IS NOT NULL GROUP BY kind, external_ref HAVING count(*) > 1 ) t"
        )
        # and the module's own text hands the operator the same read
        assert "GROUP BY kind, external_ref HAVING count(*) > 1" in " ".join(module.__doc__.split())
        assert "Not measured yet" in module.__doc__

    def test_rows_without_a_reference_are_never_counted_as_sharing(self):
        module = load_migration()
        for statement in (module.SHARED_COUNT_SQL, module.SHARED_SAMPLE_SQL):
            assert "external_ref IS NOT NULL" in str(statement)


class TestDowngrade:
    def test_it_drops_the_index_and_no_row(self, migration):
        op = migration.run("downgrade")
        assert op.calls == [("drop_index", INDEX, {"table_name": "entities"})]


class TestTheModelAndTheLoaderAgree:
    def model_index(self):
        return next(i for i in Entity.__table__.indexes if i.name == INDEX)

    def test_the_model_declares_the_same_index(self, migration):
        index = self.model_index()
        _, name, table, columns, kw = migration.run("upgrade").calls[-1]
        assert index.unique is True and kw["unique"] is True
        assert [c.name for c in index.columns] == columns
        assert index.table.name == table
        assert str(index.dialect_options["postgresql"]["where"]) == str(kw["postgresql_where"])

    def test_the_ddl_is_what_the_migration_builds(self):
        ddl = " ".join(
            str(CreateIndex(self.model_index()).compile(dialect=postgresql.dialect())).split()
        )
        assert ddl == (
            "CREATE UNIQUE INDEX uq_entities_kind_external_ref ON entities (kind, external_ref) "
            "WHERE external_ref IS NOT NULL"
        )

    def test_the_loaders_conflict_target_is_this_index(self):
        entity = er.PlannedEntity(
            kind="person",
            name="Tomas Varga",
            ref="wikidata:Q424242",
            provisional=False,
            sport_key=None,
            names=["Tomas Varga"],
            metadata={"provisional": False},
        )
        insert = str(
            er._entity_insert([entity], "cu13903:b1").compile(dialect=postgresql.dialect())
        )
        index = self.model_index()
        columns = ", ".join(c.name for c in index.columns)
        where = str(index.dialect_options["postgresql"]["where"])
        # Postgres matches ON CONFLICT to a partial unique index only by the same
        # columns AND a predicate the index's own implies: keep them identical.
        assert f"ON CONFLICT ({columns}) WHERE {where} DO NOTHING" in insert

    def test_the_loose_index_on_the_reference_stays(self):
        # a promotion asks "does another row hold this public id" by ref alone
        assert Entity.__table__.c.external_ref.index is True

    def test_the_kind_column_still_fits_every_catalog_kind(self):
        width = Entity.__table__.c.kind.type.length
        assert all(len(kind) <= width for kind in er.CATALOG_KINDS)
        assert Entity.__table__.c.external_ref.type.length == 200

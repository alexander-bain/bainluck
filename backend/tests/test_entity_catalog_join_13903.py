"""#13903: joining a catalog copy into the older row. What needs no database.

The join itself, its refusals and its undo run on real PostgreSQL in
``tests/integration/test_entity_catalog_join_pg_13903.py``. Here: the pair a grader's list
must state, what counts as a record of a join, and the task wrappers.
"""

import inspect
import json
import pathlib
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

import app.tasks.entity_seed as entity_seed
from app.services import entity_registry as er

PAIR = {
    "keep_id": 322,
    "copy_id": 31992,
    "ref": "wikidata:Q900001",
    "kind": "team",
    "keep_name": "Harbor City",
    "copy_name": "Harbor City F.C.",
}
TAG = er.catalog_tag("join-test")


def test_a_graded_pair_states_both_ids_both_names_the_kind_and_the_public_id():
    assert er.JOIN_PAIR_FIELDS == ("keep_id", "copy_id", "ref", "kind", "keep_name", "copy_name")
    assert er._join_pair_problem(PAIR) is None


@pytest.mark.parametrize(
    "change,why",
    [
        ({"keep_id": 0}, "keep_id"),
        ({"keep_id": -4}, "keep_id"),
        ({"keep_id": 3.0}, "keep_id"),
        ({"copy_id": None}, "copy_id"),
        ({"copy_id": True}, "copy_id"),
        ({"copy_id": 322}, "itself"),
        ({"ref": "bl:team:soccer:harbor city"}, "public id"),
        ({"ref": "wikidata:Q0"}, "public id"),
        ({"ref": ""}, "ref"),
        ({"kind": "club"}, "kind"),
        ({"keep_name": "  "}, "keep_name"),
        ({"copy_name": 7}, "copy_name"),
    ],
)
def test_a_pair_that_does_not_is_not_read(change, why):
    assert why in er._join_pair_problem({**PAIR, **change})


def test_a_pair_that_is_not_an_object_is_not_read():
    for pair in (None, "322,31992", [322, 31992]):
        assert "object" in er._join_pair_problem(pair)


def rows(keep=None, copy=None):
    kept = {
        "kind": "team",
        "canonical_name": "Harbor City",
        "external_ref": "team:7",
        "entity_metadata": None,
        "source_team_id": 7,
        **(keep or {}),
    }
    gone = {
        "kind": "team",
        "canonical_name": "Harbor City F.C.",
        "external_ref": PAIR["ref"],
        "entity_metadata": {"loaded_by": "cu13903:wave1"},
        "source_team_id": None,
        **(copy or {}),
    }
    return {"entity": kept, "names": []}, {"entity": gone, "names": []}


def test_the_pair_as_graded_is_not_refused():
    assert er._join_refusal(PAIR, *rows()) is None
    # the keeper's own notes may be anything but a load's mark
    assert er._join_refusal(PAIR, *rows(keep={"entity_metadata": {"former_refs": []}})) is None
    assert er._join_refusal(PAIR, *rows(keep={"entity_metadata": "not an object"})) is None


@pytest.mark.parametrize(
    "keep,copy,why",
    [
        ({"kind": "person"}, None, "kind"),
        (None, {"kind": "person"}, "kind"),
        ({"canonical_name": "Harbor Town"}, None, "name"),
        (None, {"canonical_name": "Harbor City FC"}, "name"),
        (None, {"external_ref": "wikidata:Q5"}, "public id"),
        (None, {"external_ref": None}, "public id"),
        (None, {"entity_metadata": None}, "catalog load made"),
        (None, {"entity_metadata": {"loaded_by": "someone"}}, "catalog load made"),
        ({"entity_metadata": {"loaded_by": "cu13903:wave1"}}, None, "older one"),
        (None, {"source_team_id": 7}, "bridges"),
        (
            None,
            {"entity_metadata": {"loaded_by": "cu13903:wave1", er.JOINED_KEY: [{"batch": TAG}]}},
            "taken copies",
        ),
    ],
)
def test_two_rows_that_are_not_the_graded_pair_are_refused(keep, copy, why):
    assert why in er._join_refusal(PAIR, *rows(keep, copy))


def test_a_record_of_a_join_is_one_this_batch_made_with_the_copys_id():
    mine = {"batch": TAG, "entity": {"id": 31992}, "names": []}
    notes = {
        er.JOINED_KEY: [
            mine,
            {"batch": "cu13903:another", "entity": {"id": 5}},
            {"batch": TAG, "entity": {"id": "31992"}},
            {"batch": TAG},
            "not a record",
        ]
    }
    assert er._joined_records(notes, TAG) == [mine]
    for nothing in (None, {}, {er.JOINED_KEY: None}, "text", {er.JOINED_KEY: "text"}):
        assert er._joined_records(nothing, TAG) == []


def test_what_is_written_on_the_keeper_is_plain_json():
    made = datetime(2001, 2, 3, 9, 30, tzinfo=timezone.utc)
    plain = [
        er._plain(v)
        for v in (None, True, 7, "x", {"a": 1}, [1], Decimal("0.90"), made, date(2001, 2, 3))
    ]
    assert plain == [
        None,
        True,
        7,
        "x",
        {"a": 1},
        [1],
        0.9,
        "2001-02-03T09:30:00+00:00",
        "2001-02-03",
    ]
    json.dumps(plain)


def test_the_outcomes_have_one_word_each():
    assert {
        er.JOIN_WOULD,
        er.JOIN_DONE,
        er.JOIN_ALREADY,
        er.JOIN_WAITS,
        er.JOIN_REFUSED,
        er.JOIN_NOT_FOUND,
    } == {
        "would_join",
        "joined",
        "already_joined",
        "waits",
        "refused",
        "not_found",
    }


def test_it_is_not_scheduled_and_no_route_exposes_it():
    root = pathlib.Path(er.__file__).resolve().parents[1]
    names = ("join_catalog_cop", "undo_catalog_join")
    for path in [root / "tasks" / "__init__.py", *sorted((root / "routes").glob("*.py"))]:
        text = path.read_text()
        assert not any(name in text for name in names), path.name
    celery = (
        (root / "tasks" / "celery_app.py").read_text()
        if (root / "tasks" / "celery_app.py").exists()
        else ""
    )
    assert not any(name in celery for name in names)


# --- the task wrappers ---------------------------------------------------------------------


class _Session:
    def __init__(self):
        self.rollbacks = 0

    async def rollback(self):
        self.rollbacks += 1


def wired(monkeypatch, session, **service):
    markers = []

    @asynccontextmanager
    async def _session(**kwargs):
        yield session

    async def _marker(s, ref, payload):
        markers.append((ref, payload["ok"], payload))

    async def _counts(s):
        return {"entities": 3}

    monkeypatch.setattr(entity_seed, "get_task_session", _session)
    monkeypatch.setattr(entity_seed, "_write_seed_marker", _marker)
    monkeypatch.setattr(er, "registry_counts", _counts)
    for name, fn in service.items():
        monkeypatch.setattr(er, name, fn)
    return markers


async def test_the_join_task_is_a_dry_run_unless_told_and_records_its_result(monkeypatch):
    seen = {}

    async def _join(session, pairs, *, batch, dry_run=True):
        seen.update(pairs=list(pairs), batch=batch, dry_run=dry_run)
        return {"dry_run": dry_run, "pairs_read": len(seen["pairs"])}

    monkeypatch.setattr(
        er,
        "read_catalog",
        lambda path: [PAIR, PAIR] if path.endswith("/data/entities/pairs.jsonl") else [],
    )
    markers = wired(monkeypatch, _Session(), join_catalog_copies=_join)

    out = await entity_seed.join_catalog_copies_impl("entities/pairs.jsonl", "join-test")
    assert seen == {"pairs": [PAIR, PAIR], "batch": "join-test", "dry_run": True}
    assert out["ok"] is True and out["pairs_read"] == 2 and out["file"] == "entities/pairs.jsonl"
    assert out["before"] == out["after"] == {"entities": 3}
    assert [(ref, ok) for ref, ok, _ in markers] == [("seed_diag:catalog_join", True)]

    markers.clear()
    await entity_seed.join_catalog_copies_impl(
        "entities/pairs.jsonl", "join-test", dry_run=False, write_marker=False
    )
    assert seen["dry_run"] is False and markers == []


async def test_the_undo_task_is_a_dry_run_unless_told_and_records_its_result(monkeypatch):
    seen = {}

    async def _undo(session, *, batch, dry_run=True):
        seen.update(batch=batch, dry_run=dry_run)
        return {"dry_run": dry_run, "copies_to_make_again": 4}

    markers = wired(monkeypatch, _Session(), undo_catalog_join=_undo)
    out = await entity_seed.undo_catalog_join_impl("join-test")
    assert seen == {"batch": "join-test", "dry_run": True} and out["copies_to_make_again"] == 4
    assert [(ref, ok) for ref, ok, _ in markers] == [("seed_diag:catalog_join_undo", True)]
    await entity_seed.undo_catalog_join_impl("join-test", dry_run=False, write_marker=False)
    assert seen["dry_run"] is False and len(markers) == 1


@pytest.mark.parametrize("which", ["join", "undo"])
async def test_a_failure_is_rolled_back_recorded_and_raised(monkeypatch, which):
    session = _Session()

    async def _boom(*a, **k):
        raise RuntimeError("the registry said no")

    monkeypatch.setattr(er, "read_catalog", lambda path: [PAIR])
    markers = wired(monkeypatch, session, join_catalog_copies=_boom, undo_catalog_join=_boom)
    with pytest.raises(RuntimeError):
        if which == "join":
            await entity_seed.join_catalog_copies_impl("entities/pairs.jsonl", "join-test")
        else:
            await entity_seed.undo_catalog_join_impl("join-test")
    marker = "seed_diag:catalog_join" if which == "join" else "seed_diag:catalog_join_undo"
    assert session.rollbacks == 1
    assert [(ref, ok) for ref, ok, _ in markers] == [(marker, False)]
    assert "the registry said no" in markers[0][2]["error"]


def test_the_pairs_file_must_sit_under_backend_data():
    src = inspect.getsource(entity_seed.join_catalog_copies_impl)
    assert "path = catalog_path(name)" in src and "read_catalog(path)" in src
    for bad in ["../app/config.py", "/etc/passwd", "entities/../../.env"]:
        with pytest.raises(ValueError):
            entity_seed.catalog_path(bad)

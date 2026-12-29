"""#13903, real PostgreSQL: joining a catalog copy into the older row of the same thing.

A catalog load made "Harbor City F.C." (the public id, and every market tie) beside the
older "Harbor City" (the name people type). The join keeps the older row and its id, moves
the public id and the copy's names to it, and deletes the copy. Ties are held by entity id
on the markets, so the link file is run once more and each tie follows its ref.

Invented rows in a schema of its own. No production connection.
"""

import json
import os
import uuid

import pytest
from sqlalchemy import column, event, insert, select, table, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import Entity, EntityAlias, Sport, Team
from app.services import entity_link_backfill as links
from app.services import entity_registry as er
from app.services.database import Base

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not DB_URL, reason="set SEARCH_TEST_DATABASE_URL for real PostgreSQL"),
]

#: The two columns of a market the link loader reads and writes, and no others: the loader
#: uses the same light clause, so the test's table need not be the whole market.
MARKETS = table("futures_markets", column("id"), column("market_metadata", JSONB))

LOAD = "cu13903:wave1-test"
JOIN = "join-test"
REF = "wikidata:Q900001"
KEEP, COPY, OTHER = 322, 31992, 4000
PAIR = {
    "keep_id": KEEP,
    "copy_id": COPY,
    "ref": REF,
    "kind": "team",
    "keep_name": "Harbor City",
    "copy_name": "Harbor City F.C.",
}


@pytest.fixture
async def rig(tmp_path):
    schema = "test_join_13903_" + uuid.uuid4().hex
    # The search path as well as the map: the raw statements below name no schema, and without
    # it they would reach whatever tables the test database holds under the same names.
    engine = create_async_engine(
        DB_URL,
        execution_options={"schema_translate_map": {None: schema}},
        connect_args={"server_settings": {"search_path": schema}},
    )
    writes: list[str] = []
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[Sport.__table__, Team.__table__, Entity.__table__, EntityAlias.__table__],
            )
            await conn.execute(
                text(
                    f'CREATE TABLE "{schema}".futures_markets '
                    "(id integer PRIMARY KEY, market_metadata jsonb)"
                )
            )

        def note(_c, _u, sql, *_):
            if sql.lstrip().split(" ", 1)[0].upper() in {"INSERT", "UPDATE", "DELETE"}:
                writes.append(sql)

        event.listen(engine.sync_engine, "before_cursor_execute", note)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            session.add(Sport(id=1, key="soccer_harbor", name="Harbor league"))
            await session.flush()
            session.add(Team(id=7, sport_id=1, name="Harbor City"))
            await session.flush()
            session.add_all(
                [
                    Entity(
                        id=KEEP,
                        kind="team",
                        canonical_name="Harbor City",
                        sport_id=1,
                        sport_key="soccer_harbor",
                        source_team_id=7,
                        external_ref="team:7",
                        confidence=0.9,
                    ),
                    Entity(
                        id=COPY,
                        kind="team",
                        canonical_name="Harbor City F.C.",
                        external_ref=REF,
                        entity_metadata={"loaded_by": LOAD, "wikidata": {"sitelinks": 41}},
                        confidence=1.0,
                    ),
                    Entity(
                        id=OTHER, kind="team", canonical_name="Quay United", external_ref="team:9"
                    ),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    _name(KEEP, "Harbor City", "canonical", "seed_teams", 1.0),
                    _name(KEEP, "HCY", "abbreviation", "seed_teams", 0.8),
                    _name(COPY, "Harbor City F.C.", "canonical", LOAD, 1.0),
                    _name(COPY, "Harbor City Football Club", "common_name", LOAD, 0.9),
                    _name(OTHER, "Quay United", "canonical", "seed_teams", 1.0),
                ]
            )
            await session.execute(
                insert(MARKETS),
                [
                    {"id": 1, "market_metadata": _links([COPY], [OTHER])},
                    {"id": 2, "market_metadata": {"x": 1, **_links([], [OTHER, COPY])}},
                    {"id": 3, "market_metadata": _links([OTHER], [])},
                ],
            )
            await session.commit()
        link_file = tmp_path / "links.jsonl"
        link_file.write_text(
            "\n".join(
                json.dumps(row)
                for row in (
                    _tie(1, REF, "Harbor City F.C.", "title"),
                    _tie(1, "team:9", "Quay United", "option"),
                    _tie(2, REF, "Harbor City F.C.", "option"),
                    _tie(2, "team:9", "Quay United", "option"),
                    _tie(3, "team:9", "Quay United", "title"),
                )
            )
        )
        writes.clear()
        yield maker, writes, str(link_file)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await engine.dispose()


def _name(entity_id, alias, alias_type, source, confidence):
    return EntityAlias(
        entity_id=entity_id,
        alias=alias,
        alias_norm=er.normalize_alias(alias),
        alias_type=alias_type,
        source=source,
        confidence=confidence,
    )


def _links(title, options):
    return {links.LINKS_KEY: {"batch": LOAD, "title": title, "options": options}}


def _tie(market_id, ref, name, role):
    return {
        "market_id": market_id,
        "ref": ref,
        "kind": "team",
        "name": name,
        "role": role,
        "how": "test",
    }


async def registry(session):
    """Every entity and every name, as plain values (no clock columns, no name-row ids)."""
    entities = {
        row.id: (
            row.kind,
            row.canonical_name,
            row.sport_id,
            row.sport_key,
            row.source_team_id,
            row.external_ref,
            row.entity_metadata,
            float(row.confidence) if row.confidence is not None else None,
        )
        for row in await session.execute(
            select(
                Entity.id,
                Entity.kind,
                Entity.canonical_name,
                Entity.sport_id,
                Entity.sport_key,
                Entity.source_team_id,
                Entity.external_ref,
                Entity.entity_metadata,
                Entity.confidence,
            )
        )
    }
    names = sorted(
        (a.entity_id, a.alias, a.alias_norm, a.alias_type, a.source, float(a.confidence))
        for a in (await session.execute(select(EntityAlias))).scalars()
    )
    return entities, names


async def ties(session):
    rows = await session.execute(
        text("SELECT id, market_metadata FROM futures_markets ORDER BY id")
    )
    return {
        market_id: (md[links.LINKS_KEY]["title"], md[links.LINKS_KEY]["options"])
        for market_id, md in rows
    }


async def who_is(session, name):
    found = await er.resolve_aliases(session, [name], kind="team")
    return found[name].id if name in found else None


# --- the dry run ---------------------------------------------------------------------------


async def test_a_dry_run_says_what_it_would_do_and_writes_nothing(rig):
    maker, writes, _ = rig
    async with maker() as session:
        before = await registry(session)
        said = await er.join_catalog_copy(session, PAIR, batch=JOIN)
        await session.commit()
        assert said["status"] == er.JOIN_WOULD and said["dry_run"] is True
        assert said["names_to_add"] == ["Harbor City F.C.", "Harbor City Football Club"]
        assert said["former_ref"] == "team:7"
        assert await registry(session) == before
    async with maker() as session:
        assert await registry(session) == before, "nothing was left for a later commit either"
    # the trial delete inside the savepoint is the only write statement, and it was rolled back
    assert all(sql.lstrip().upper().startswith("DELETE") for sql in writes)


async def test_dry_run_is_the_default_everywhere():
    import inspect

    import app.tasks.entity_seed as seed

    for fn in (er.join_catalog_copy, er.join_catalog_copies, er.undo_catalog_join):
        assert inspect.signature(fn).parameters["dry_run"].default is True
    for fn in (seed.join_catalog_copies_impl, seed.undo_catalog_join_impl):
        assert inspect.signature(fn).parameters["dry_run"].default is True


# --- the join ------------------------------------------------------------------------------


async def test_the_older_row_stays_and_takes_the_public_id_and_the_names(rig):
    maker, _, _ = rig
    async with maker() as session:
        assert await who_is(session, "Harbor City Football Club") == COPY
        done = await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=False)
        assert done["status"] == er.JOIN_DONE and done["names_added"] == 2
        assert done["names_dropped"] == []
    async with maker() as session:
        entities, names = await registry(session)
        assert COPY not in entities and set(entities) == {KEEP, OTHER}
        kind, name, sport_id, sport_key, team_id, ref, notes, confidence = entities[KEEP]
        assert (kind, name, sport_id, sport_key, team_id) == (
            "team",
            "Harbor City",
            1,
            "soccer_harbor",
            7,
        )
        assert ref == REF and confidence == 1.0
        assert notes["former_refs"] == ["team:7"] and notes["promoted_by"] == f"cu13903:{JOIN}"
        for typed in ("Harbor City", "HCY", "Harbor City F.C.", "Harbor City Football Club"):
            assert await who_is(session, typed) == KEEP, typed
        added = [n for n in names if n[4] == f"cu13903:{JOIN}"]
        assert [(n[0], n[1]) for n in added] == [
            (KEEP, "Harbor City F.C."),
            (KEEP, "Harbor City Football Club"),
        ]
        assert entities[OTHER][5] == "team:9", "no other row is touched"


async def test_what_the_copy_was_is_written_on_the_row_that_stays(rig):
    maker, _, _ = rig
    async with maker() as session:
        await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=False)
        entities, _ = await registry(session)
        (record,) = entities[KEEP][6][er.JOINED_KEY]
        assert record["batch"] == f"cu13903:{JOIN}"
        assert record["entity"]["id"] == COPY and record["entity"]["external_ref"] == REF
        assert record["entity"]["canonical_name"] == "Harbor City F.C."
        assert record["entity"]["entity_metadata"] == {
            "loaded_by": LOAD,
            "wikidata": {"sitelinks": 41},
        }
        assert [
            (n["alias"], n["alias_type"], n["source"], n["confidence"]) for n in record["names"]
        ] == [
            ("Harbor City F.C.", "canonical", LOAD, 1.0),
            ("Harbor City Football Club", "common_name", LOAD, 0.9),
        ]


async def test_a_second_run_of_a_joined_pair_changes_nothing(rig):
    maker, _, _ = rig
    async with maker() as session:
        await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=False)
        after = await registry(session)
        for dry in (True, False):
            again = await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=dry)
            assert again["status"] == er.JOIN_ALREADY
        assert await registry(session) == after


async def test_the_ties_follow_when_the_link_file_is_run_once_more(rig):
    maker, _, link_file = rig
    async with maker() as session:
        assert await ties(session) == {
            1: ([COPY], [OTHER]),
            2: ([], [OTHER, COPY]),
            3: ([OTHER], []),
        }
        await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=False)
        moved = await links.backfill_entity_links(
            session, link_file, batch="wave1-test", dry_run=False
        )
        assert moved["markets_written"] == 2
        assert await ties(session) == {
            1: ([KEEP], [OTHER]),
            2: ([], [KEEP, OTHER]),
            3: ([OTHER], []),
        }
        kept = (
            await session.execute(text("SELECT market_metadata FROM futures_markets WHERE id = 2"))
        ).scalar_one()
        assert kept["x"] == 1, "every other key of the market stays"


# --- the undo ------------------------------------------------------------------------------


async def test_the_undo_makes_the_copy_again_under_its_own_id(rig):
    maker, _, link_file = rig
    async with maker() as session:
        before, ties_before = await registry(session), await ties(session)
        await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=False)
        await links.backfill_entity_links(session, link_file, batch="wave1-test", dry_run=False)

        asked = await er.undo_catalog_join(session, batch=JOIN)
        assert asked["dry_run"] is True and asked["copies_to_make_again"] == 1
        assert asked["names_the_join_added"] == 2 and "copies_made_again" not in asked
        assert COPY not in (await registry(session))[0], "a dry run made nothing"

        undone = await er.undo_catalog_join(session, batch=JOIN, dry_run=False)
        assert undone["copies_made_again"] == 1 and undone["copies_left_out"] == []
        await links.backfill_entity_links(session, link_file, batch="wave1-test", dry_run=False)
    async with maker() as session:
        after = await registry(session)
        # The one thing left behind is ``remove_catalog_batch``'s own: an emptied list.
        entities = dict(after[0])
        kept = list(entities[KEEP])
        assert kept[6] == {"former_refs": []}
        kept[6] = None
        entities[KEEP] = tuple(kept)
        assert (entities, after[1]) == before
        assert await ties(session) == ties_before
        assert await who_is(session, "Harbor City Football Club") == COPY
        assert await who_is(session, "Harbor City") == KEEP


async def test_the_undo_takes_back_only_the_batch_it_is_given(rig):
    maker, _, _ = rig
    async with maker() as session:
        await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=False)
        joined = await registry(session)
        other = await er.undo_catalog_join(session, batch="another-batch", dry_run=False)
        assert other["copies_to_make_again"] == 0 and other["copies_made_again"] == 0
        assert await registry(session) == joined


async def test_a_copy_whose_public_id_is_still_held_is_left_out_and_nothing_breaks(rig):
    """Another row took the keeper's old ref meanwhile, so the keeper cannot give the public
    id back. The copy is not made beside it (the pair of kind and ref is unique)."""
    maker, _, _ = rig
    async with maker() as session:
        await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=False)
        session.add(
            Entity(id=5000, kind="team", canonical_name="Harbor Reserves", external_ref="team:7")
        )
        await session.commit()
        undone = await er.undo_catalog_join(session, batch=JOIN, dry_run=False)
        assert undone["promotions_not_restored"] == [
            {"entity_id": KEEP, "former_ref": "team:7", "held_by": 5000}
        ]
        assert undone["copies_made_again"] == 0
        assert undone["copies_left_out"] == [{"copy_id": COPY, "keep_id": KEEP, "in_the_way": KEEP}]
        entities, _ = await registry(session)
        assert COPY not in entities and entities[KEEP][5] == REF
        assert len(entities[KEEP][6][er.JOINED_KEY]) == 1, "the record waits on the keeper"


async def test_a_copy_whose_id_is_taken_is_left_out_and_a_second_run_finishes(rig):
    maker, _, _ = rig
    async with maker() as session:
        await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=False)
        session.add(Entity(id=COPY, kind="person", canonical_name="Someone Else"))
        await session.commit()
        undone = await er.undo_catalog_join(session, batch=JOIN, dry_run=False)
        assert undone["copies_made_again"] == 0
        assert undone["copies_left_out"] == [{"copy_id": COPY, "keep_id": KEEP, "in_the_way": COPY}]
        entities, _ = await registry(session)
        assert entities[KEEP][5] == "team:7", "the keeper has its own ref back all the same"
        assert len(entities[KEEP][6][er.JOINED_KEY]) == 1, "the record waits on the keeper"

        await session.execute(text("DELETE FROM entities WHERE id = :i"), {"i": COPY})
        await session.commit()
        again = await er.undo_catalog_join(session, batch=JOIN, dry_run=False)
        assert again["copies_made_again"] == 1
        entities, _ = await registry(session)
        assert entities[COPY][5] == REF and er.JOINED_KEY not in entities[KEEP][6]


# --- what is refused -----------------------------------------------------------------------


async def _spoil(session, sql, **params):
    await session.execute(text(sql), params)
    await session.commit()


REFUSALS = {
    "the keeper's name is not the graded one": ({"keep_name": "Harbor Town"}, None, "name"),
    "the copy's name is not the graded one": ({"copy_name": "Harbor City FC"}, None, "name"),
    "another kind was graded": ({"kind": "person"}, None, "kind"),
    "another public id was graded": ({"ref": "wikidata:Q5"}, None, "public id"),
    "no catalog load made the copy": (
        {},
        "UPDATE entities SET entity_metadata = '{\"note\": 1}' WHERE id = 31992",
        "catalog load made",
    ),
    "a catalog load made the keeper": (
        {},
        'UPDATE entities SET entity_metadata = \'{"loaded_by": "cu13903:x"}\' WHERE id = 322',
        "older one",
    ),
    "the keeper already holds a public id": (
        {},
        "UPDATE entities SET external_ref = 'wikidata:Q77' WHERE id = 322",
        "public id",
    ),
    "the copy bridges to a team row": (
        {},
        "UPDATE entities SET source_team_id = 7 WHERE id = 31992",
        "bridges",
    ),
    "the copy has taken copies in itself": (
        {},
        "UPDATE entities SET entity_metadata = "
        '\'{"loaded_by": "cu13903:x", "joined_copies": [{"batch": "cu13903:y"}]}\' '
        "WHERE id = 31992",
        "taken copies",
    ),
    "another entity carries one of the copy's names": ({}, "a second holder", "would be lost"),
}


@pytest.mark.parametrize("case", REFUSALS, ids=list(REFUSALS))
@pytest.mark.parametrize("dry_run", [True, False], ids=["dry run", "real run"])
async def test_a_pair_that_is_not_the_graded_one_is_refused_and_nothing_changes(rig, case, dry_run):
    maker, _, _ = rig
    changed, spoil, why = REFUSALS[case]
    async with maker() as session:
        if spoil == "a second holder":
            session.add(_name(OTHER, "Harbor City F.C.", "common_name", "seed_teams", 1.0))
            await session.commit()
        elif spoil:
            await _spoil(session, spoil)
        before = await registry(session)
        said = await er.join_catalog_copy(session, {**PAIR, **changed}, batch=JOIN, dry_run=dry_run)
        await session.commit()
        assert said["status"] == er.JOIN_REFUSED and why in said["why"], said
    async with maker() as session:
        assert await registry(session) == before


async def test_a_keeper_with_a_same_name_copy_in_its_sport_waits(rig):
    maker, _, _ = rig
    async with maker() as session:
        session.add(
            Entity(id=323, kind="team", canonical_name="Harbor City", sport_key="soccer_other")
        )
        await session.commit()
        before = await registry(session)
        for dry in (True, False):
            said = await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=dry)
            assert said["status"] == er.JOIN_WAITS and said["copies"] == [323]
        assert await registry(session) == before


@pytest.mark.parametrize(
    "pair,why",
    [
        ("not a pair", "object"),
        ({**PAIR, "keep_id": "322"}, "keep_id"),
        ({**PAIR, "copy_id": True}, "copy_id"),
        ({**PAIR, "copy_id": KEEP}, "itself"),
        ({**PAIR, "ref": "team:7"}, "public id"),
        ({**PAIR, "kind": "club"}, "kind"),
        ({k: v for k, v in PAIR.items() if k != "copy_name"}, "copy_name"),
    ],
)
async def test_a_pair_that_cannot_be_read_is_refused_before_any_read(rig, pair, why):
    maker, writes, _ = rig
    async with maker() as session:
        said = await er.join_catalog_copy(session, pair, batch=JOIN, dry_run=False)
        assert said["status"] == er.JOIN_REFUSED and why in said["why"]
    assert writes == []


async def test_a_row_that_is_not_there_is_said_so(rig):
    maker, _, _ = rig
    async with maker() as session:
        gone = await er.join_catalog_copy(
            session, {**PAIR, "copy_id": 99}, batch=JOIN, dry_run=False
        )
        none = await er.join_catalog_copy(
            session, {**PAIR, "keep_id": 98}, batch=JOIN, dry_run=False
        )
        assert (gone["status"], none["status"]) == (er.JOIN_NOT_FOUND, er.JOIN_NOT_FOUND)


async def test_a_refusal_at_the_last_step_takes_the_note_and_the_delete_back(rig, monkeypatch):
    """``promote`` says yes in the trial and no on the real call: the copy must still be there."""
    maker, _, _ = rig
    real = er.promote

    async def fickle(session, entity_id, public_id, *, batch, names=(), dry_run=True):
        if dry_run:
            return await real(session, entity_id, public_id, batch=batch, names=names)
        return {"status": "refused", "why": "changed its mind", "names_dropped": []}

    monkeypatch.setattr(er, "promote", fickle)
    async with maker() as session:
        before = await registry(session)
        said = await er.join_catalog_copy(session, PAIR, batch=JOIN, dry_run=False)
        assert said["status"] == er.JOIN_REFUSED and said["why"] == "changed its mind"
        # The next pair of a list commits on this same session. Nothing of the refused
        # pair may be left for that commit to carry.
        await session.commit()
    async with maker() as session:
        assert await registry(session) == before


# --- a list of pairs -----------------------------------------------------------------------


async def test_a_list_is_counted_by_outcome_and_says_why_for_each_pair_not_joined(rig):
    maker, _, _ = rig
    pairs = [PAIR, {**PAIR, "keep_name": "Harbor Town"}, {**PAIR, "copy_id": 99}]
    async with maker() as session:
        dry = await er.join_catalog_copies(session, pairs, batch=JOIN)
        assert dry["pairs_by_outcome"] == {"not_found": 1, "refused": 1, "would_join": 1}
        assert dry["pairs_read"] == 3 and dry["names_that_move"] == 2 and dry["dry_run"] is True
        assert [one["status"] for one in dry["not_joined"]] == ["refused", "not_found"]

        real = await er.join_catalog_copies(session, pairs, batch=JOIN, dry_run=False)
        # The first pair is joined. The second names the same two ids, and that copy is now
        # on record as joined into that keeper; the third's copy was never there.
        assert real["pairs_by_outcome"] == {"already_joined": 1, "joined": 1, "not_found": 1}
        again = await er.join_catalog_copies(session, [PAIR], batch=JOIN, dry_run=False)
        assert again["pairs_by_outcome"] == {"already_joined": 1} and again["not_joined"] == []

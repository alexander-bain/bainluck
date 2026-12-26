"""#13903 — ``"no_alias": true``: an entity whose only name another kind already holds.

The registry has a team called France, so the loader refuses the country: two
holders of "France" would leave the name unresolved everywhere. That also threw
away the country's ties to its markets. A row that asks for ``no_alias`` is made
with no name in ``entity_aliases``, and its markets reach it by id.

What must hold:

1. no name is ever added for such a row, held or free, main or second;
2. so every name that resolved before still resolves to the same entity;
3. a name its OWN kind holds still stops it (one real thing, one entity), also
   when that other entity has no name either and only its id would show it;
4. it is opt-in, row by row: a file without the flag loads as it always did;
5. it can be loaded twice, tied to its markets, and taken back like any other.
"""

import itertools
import json

import pytest
from sqlalchemy.dialects import postgresql

from app.services import entity_link_backfill as lb
from app.services import entity_registry as er


def row(name, qid, kind="place", names=None, no_alias=True, **extra):
    out = {"kind": kind, "name": name, "ref": f"wikidata:Q{qid}", "names": names or [name], **extra}
    if no_alias is not None:
        out["no_alias"] = no_alias
    return out


FRANCE = row("France", 142)
TEAMS = {
    "france": [er.Holder(11, "team", None), er.Holder(12, "team", "wikidata:Q47774")],
    "california": [er.Holder(13, "team", None), er.Holder(14, "person", "person:golf:california")],
}


def plan(rows, holders=None, loaded=None, unnamed=None):
    return er.plan_catalog_load(
        rows, holders=holders or {}, loaded_refs=loaded or set(), unnamed=unnamed
    )


def sql(stmt):
    return str(stmt.compile(dialect=postgresql.dialect()))


class TestTheEntityIsMadeAndNoNameIs:
    def test_a_country_beside_a_team_of_that_name(self):
        p = plan([FRANCE, row("California", 99)], TEAMS)
        assert [(e.kind, e.name, e.ref, e.names) for e in p.create] == [
            ("place", "France", "wikidata:Q142", []),
            ("place", "California", "wikidata:Q99", []),
        ]
        assert p.skipped == [] and p.names_dropped == []
        assert p.summary()["entities_to_make"] == 2
        assert p.summary()["names_to_make"] == 0
        assert p.summary()["entities_without_a_name"] == 2

    def test_the_mark_is_kept_on_the_entity(self):
        entity = plan([FRANCE], TEAMS).create[0]
        assert entity.metadata["no_alias"] is True and entity.metadata["provisional"] is False

    def test_a_free_name_is_not_taken_either(self):
        # the flag means no name, not "no name unless one is free today": what a
        # load does must not depend on who held the name that morning
        p = plan([row("Indianapolis", 6346)], {})
        assert p.create[0].names == []

    def test_second_names_are_reported_not_quietly_lost(self):
        p = plan([row("Saudi Arabia", 851, names=["Saudi Arabia", "Saudi"])], {})
        assert p.create[0].names == []
        assert p.names_dropped == [
            {"why": er.SKIP_NO_ALIAS, "ref": "wikidata:Q851", "kind": "place", "name": "Saudi"}
        ]

    def test_an_entity_of_our_own_may_ask_for_it_too(self):
        own = {
            "kind": "creative_work",
            "name": "Sinners",
            "ref": "bl:creative_work:film:sinners",
            "provisional": True,
            "no_alias": True,
        }
        p = plan([own], {"sinners": [er.Holder(9, "person", "person:golf:sinners")]})
        assert p.create[0].names == [] and p.create[0].provisional is True


class TestItIsOptIn:
    def test_without_the_flag_the_country_is_still_refused(self):
        for flag in (None, False):
            p = plan([row("France", 142, no_alias=flag)], TEAMS)
            assert p.create == [] and p.skipped[0]["why"] == er.SKIP_OTHER_KIND

    def test_an_ordinary_row_carries_no_mark(self):
        entity = plan([row("Ludvig Aberg", 1, kind="person", no_alias=None)]).create[0]
        assert "no_alias" not in entity.metadata and entity.names == ["Ludvig Aberg"]

    @pytest.mark.parametrize("value", ["true", "yes", 1, 0, None, [], {}])
    def test_a_flag_that_is_not_true_or_false_stops_the_row(self, value):
        bad = {**FRANCE, "no_alias": value}
        p = plan([bad], TEAMS)
        assert p.create == []
        assert p.skipped == [
            {"why": er.SKIP_INVALID, "detail": "no_alias is not true or false", "row": 1}
        ]

    def test_only_the_row_that_asks_is_treated_so(self):
        p = plan([FRANCE, row("California", 99, no_alias=False)], TEAMS)
        assert [e.name for e in p.create] == ["France"]
        assert [(s["name"], s["why"]) for s in p.skipped] == [("California", er.SKIP_OTHER_KIND)]


class TestItsOwnKindStillStopsIt:
    def test_a_registry_row_of_its_kind_under_that_name(self):
        holders = {"france": [*TEAMS["france"], er.Holder(77, "place", "wikidata:Q999")]}
        p = plan([FRANCE], holders)
        assert p.create == []
        assert p.skipped[0]["why"] == er.SKIP_SAME_KIND
        assert p.skipped[0]["held_by"] == [(77, "place")]

    def test_an_earlier_entity_that_no_name_leads_to(self):
        # the alias look-up cannot show it: it has no alias
        unnamed = {("place", "france"): [er.Holder(500, "place", "bl:place:politics:france")]}
        p = plan([FRANCE], TEAMS, unnamed=unnamed)
        assert p.create == [] and p.skipped[0]["why"] == er.SKIP_SAME_KIND
        assert p.skipped[0]["held_by"] == [(500, "place")]

    def test_the_row_is_no_clash_with_itself(self):
        # the refs are read before the unnamed entities: another run may make this very
        # row in between. The insert's ON CONFLICT settles it, so it is not a namesake
        unnamed = {("place", "france"): [er.Holder(500, "place", "wikidata:Q142")]}
        p = plan([FRANCE], TEAMS, unnamed=unnamed)
        assert [e.ref for e in p.create] == ["wikidata:Q142"] and p.skipped == []

    def test_that_earlier_entity_also_stops_an_ordinary_row_of_its_kind(self):
        unnamed = {("place", "indianapolis"): [er.Holder(501, "place", "wikidata:Q6346")]}
        p = plan([row("Indianapolis", 1, no_alias=None)], {}, unnamed=unnamed)
        assert p.create == [] and p.skipped[0]["why"] == er.SKIP_SAME_KIND

    def test_but_not_a_row_of_another_kind(self):
        # it claims no name, so a team may still take a free one
        unnamed = {("place", "indianapolis"): [er.Holder(501, "place", "wikidata:Q6346")]}
        p = plan([row("Indianapolis", 1, kind="team", no_alias=None)], {}, unnamed=unnamed)
        assert p.create[0].names == ["Indianapolis"]

    def test_two_rows_of_one_kind_and_name_in_the_file_both_wait(self):
        for flags in ((True, True), (True, None), (None, True)):
            rows = [row("Georgia", 230, no_alias=flags[0]), row("Georgia", 1428, no_alias=flags[1])]
            p = plan(rows)
            assert p.create == [], flags
            assert [s["why"] for s in p.skipped] == [er.SKIP_IN_FILE] * 2, flags
            assert all(s["refs"] == ["wikidata:Q1428", "wikidata:Q230"] for s in p.skipped), flags

    def test_a_must_not_name_stays_out(self):
        p = plan([row("George Russell", 3046487, kind="person")])
        assert p.create == [] and p.skipped[0]["why"] == er.SKIP_MUST_NOT


class TestItNeverBlocksAnother:
    def test_a_team_keeps_its_second_name_when_the_country_asks_for_none(self):
        team = row(
            "France national football team",
            47774,
            kind="team",
            names=["France national football team", "France"],
            no_alias=None,
        )
        both = plan([team, FRANCE])
        assert {e.ref: e.names for e in both.create} == {
            "wikidata:Q47774": ["France national football team", "France"],
            "wikidata:Q142": [],
        }
        # and without the flag, the two still block each other's use of "France"
        neither = plan([team, row("France", 142, no_alias=None)])
        assert {e.ref: e.names for e in neither.create} == {
            "wikidata:Q47774": ["France national football team"]
        }

    REGISTRY = {
        "france": [er.Holder(11, "team", None)],
        "georgia": [er.Holder(12, "team", None)],
        "canada": [er.Holder(13, "team", None), er.Holder(14, "person", "person:golf:canada")],
        "viktor hovland": [er.Holder(31, "person", "person:golf_pga:viktor hovland")],
    }
    POOL = [
        FRANCE,
        row("Georgia", 230),
        row("Georgia", 1428),
        row("Canada", 16),
        row("Ink", 4, kind="creative_work"),
        row("Ink", 5, kind="team", no_alias=None),
        row("France", 47774, kind="team", names=["France", "Les Bleus"], no_alias=None),
        row("Viktor Hovland", 56184515, kind="person"),
    ]

    def test_no_order_of_rows_changes_who_holds_a_name(self):
        """Every name keeps its holders, whatever ``no_alias`` rows a file mixes in."""
        checked = 0
        for size in range(1, len(self.POOL) + 1):
            for rows in itertools.islice(itertools.permutations(self.POOL, size), 300):
                p = plan(list(rows), self.REGISTRY)
                for entity in p.create:
                    asked = next(r for r in rows if r["ref"] == entity.ref).get("no_alias")
                    if asked:
                        assert entity.names == []
                    for name in entity.names:
                        assert er.normalize_alias(name) not in self.REGISTRY
                keys = [(e.kind, er.normalize_alias(e.name)) for e in p.create]
                assert len(keys) == len(set(keys)), "one kind and name, two entities"
                checked += 1
        assert checked > 1000


class Result:
    def __init__(self, rows=(), rowcount=0):
        self._rows, self.rowcount = list(rows), rowcount

    def __iter__(self):
        return iter(self._rows)


class ScriptedSession:
    def __init__(self, script=()):
        self.script, self.statements, self.commits = list(script), [], 0

    async def execute(self, stmt, *args, **kwargs):
        self.statements.append(stmt)
        return self.script.pop(0) if self.script else Result()

    async def commit(self):
        self.commits += 1


def catalog(tmp_path, rows):
    path = tmp_path / "b2.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return str(path)


class TestTheLoad:
    HELD = [("france", 11, "team", None), ("california", 13, "team", None)]
    ROWS = [FRANCE, row("California", 99)]

    async def test_a_real_load_writes_entities_and_touches_no_name(self, tmp_path):
        session = ScriptedSession(
            [
                Result(self.HELD),
                Result(),
                Result(),
                Result(),
                Result([(900, "place", "wikidata:Q142"), (901, "place", "wikidata:Q99")]),
            ]
        )
        out = await er.seed_from_catalog(
            session, catalog(tmp_path, self.ROWS), batch="wave1b", dry_run=False
        )
        assert out["entities_made"] == 2 and out["names_made"] == 0
        assert out["entities_without_a_name"] == 2 and out["rows_skipped"] == 0
        writes = [sql(s) for s in session.statements if sql(s).startswith("INSERT")]
        assert len(writes) == 1 and writes[0].startswith("INSERT INTO entities ")
        assert not any("INSERT INTO entity_aliases" in w for w in writes)
        made = session.statements[-1].compile(dialect=postgresql.dialect()).params
        marks = [v for k, v in made.items() if k.startswith("entity_metadata")]
        assert [m["no_alias"] for m in marks] == [True, True]
        assert {m["loaded_by"] for m in marks} == {"cu13903:wave1b"}

    async def test_named_and_unnamed_rows_share_one_batch(self, tmp_path):
        rows = [FRANCE, row("Ludvig Aberg", 3, kind="person", no_alias=None)]
        session = ScriptedSession(
            [
                Result(self.HELD),
                Result(),
                Result(),
                Result(),
                Result([(900, "place", "wikidata:Q142"), (902, "person", "wikidata:Q3")]),
                Result(rowcount=1),
            ]
        )
        out = await er.seed_from_catalog(
            session, catalog(tmp_path, rows), batch="wave1b", dry_run=False
        )
        assert out["entities_made"] == 2 and out["names_made"] == 1
        names = session.statements[-1].compile(dialect=postgresql.dialect()).params
        assert [v for k, v in names.items() if k.startswith("alias_m")] == ["Ludvig Aberg"]
        assert [v for k, v in names.items() if k.startswith("entity_id")] == [902]

    async def test_a_second_run_makes_nothing(self, tmp_path):
        session = ScriptedSession(
            [
                Result(self.HELD),
                Result([("place", "wikidata:Q142"), ("place", "wikidata:Q99")]),
                Result(),
                Result([(900, "place", "wikidata:Q142", "France")]),
            ]
        )
        out = await er.seed_from_catalog(
            session, catalog(tmp_path, self.ROWS), batch="wave1b", dry_run=False
        )
        assert out["entities_made"] == 0 and session.commits == 0
        assert out["rows_skipped_by_reason"] == {er.SKIP_LOADED: 2}

    async def test_the_loader_finds_an_unnamed_entity_by_its_own_name(self, tmp_path):
        # another file, another ref, the same country: nothing in entity_aliases shows it
        other = {**FRANCE, "ref": "wikidata:Q999142"}
        session = ScriptedSession(
            [
                Result(self.HELD),
                Result(),
                Result(),
                Result([(900, "place", "wikidata:Q142", "France")]),
            ]
        )
        out = await er.seed_from_catalog(session, catalog(tmp_path, [other]), batch="later")
        assert out["entities_to_make"] == 0
        assert out["rows_skipped_by_reason"] == {er.SKIP_SAME_KIND: 1}
        asked = session.statements[-1].compile(dialect=postgresql.dialect())
        assert "entity_metadata ->> " in str(asked)
        assert {"no_alias", "true"} <= set(asked.params.values())  # JSON true reads as 'true'


class TestItsMarketsReachIt:
    def test_a_tie_needs_the_ref_and_the_kind_not_a_name(self):
        links = [
            {"market_id": 5, "ref": "wikidata:Q142", "kind": "place", "role": "title"},
            {"market_id": 6, "ref": "wikidata:Q142", "kind": "team", "role": "option"},
        ]
        state = lb.MarketState(shape="object", links=None)
        p = lb.plan_link_backfill(
            links,
            entity_ids={("place", "wikidata:Q142"): 900},
            kinds_by_ref={"wikidata:Q142": {"place"}},
            markets={5: state, 6: state},
            tag="cu13903:wave1",
        )
        assert p.write[5]["title"] == [900] and 6 not in p.write
        assert [s["why"] for s in p.skipped_links] == [lb.SKIP_KIND]

    async def test_the_helper_never_reads_the_name_table(self):
        session = ScriptedSession()
        await lb._snapshot(session, {"wikidata:Q142"}, {5})
        assert session.statements
        assert not any("entity_aliases" in sql(s) for s in session.statements)

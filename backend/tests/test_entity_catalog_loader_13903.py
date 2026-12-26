"""#13903 — the catalog loader: what it may put in the entity registry, and what it may not.

``seed_from_catalog`` reads a file of entities built offline (public items the
linker tied to a market, and entities of our own) and loads them into
``entities`` / ``entity_aliases``. Three rules are pinned here:

1. **Nothing that resolves today may stop resolving.** ``resolve_aliases``
   returns nothing for a name two entities share, so a name an entity already
   carries is never loaded: a place "Georgia" beside the team "Georgia" would
   turn a working name into an unresolved one.
2. **A must-not name is never tied by name alone.** The epic's list (#13897)
   starts with George Russell, an F1 driver and a musician.
3. **Every row can be taken back**: ``loaded_by`` on the entity, ``source`` on
   its names, one tag per batch.

The decision is a pure function, so these run with no database. The statements
the loader would send are compiled for Postgres and read. Dry run is the
default everywhere, and that is pinned too.
"""

import gzip
import itertools
import json
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.dialects import postgresql

import app.tasks.entity_seed as entity_seed
from app.services import entity_registry as er

GEORGE = "George Russell"


def public(name, qid, kind="person", names=None, **extra):
    return {
        "kind": kind,
        "name": name,
        "ref": f"wikidata:Q{qid}",
        "names": names or [name],
        **extra,
    }


def own(name, kind="person", scope="golf", **extra):
    return {
        "kind": kind,
        "name": name,
        "ref": f"bl:{kind}:{scope}:{er.normalize_alias(name)}",
        "provisional": True,
        "scope": scope,
        **extra,
    }


def plan(rows, holders=None, loaded=None):
    return er.plan_catalog_load(rows, holders=holders or {}, loaded_refs=loaded or set())


def sql(stmt):
    return str(stmt.compile(dialect=postgresql.dialect()))


# ------------------------------------------------------------------ constants


class TestKindsAndTags:
    def test_the_four_engine_kinds_are_untouched(self):
        assert er.ENTITY_KINDS == {"team", "person", "event_concept", "competition"}

    def test_catalog_kinds_add_three(self):
        assert er.CATALOG_KINDS - er.ENTITY_KINDS == {"organisation", "place", "creative_work"}
        # the column is String(20): a longer kind would be cut on insert
        assert all(len(k) <= 20 for k in er.CATALOG_KINDS)

    @pytest.mark.parametrize(
        "kind,word",
        [
            ("team", "team"),
            ("person", "person"),
            ("organisation", "org"),
            ("place", "place"),
            ("creative_work", "work"),
            ("event_concept", "event"),
            ("competition", "event"),
        ],
    )
    def test_every_catalog_kind_has_the_enrichments_word(self, kind, word):
        assert er.mention_type_for_kind(kind) == word

    def test_a_kind_with_no_word_is_none_not_a_guess(self):
        assert er.mention_type_for_kind("seed_diag") is None
        assert er.mention_type_for_kind(None) is None
        assert set(er._MENTION_TYPE_BY_KIND) == set(er.CATALOG_KINDS)

    def test_the_tag_names_its_batch(self):
        assert er.catalog_tag("20261226-a") == "cu13903:20261226-a"
        # entity_aliases.source is String(50)
        assert len(er.catalog_tag("a" * 32)) <= 50

    @pytest.mark.parametrize(
        "bad", ["", "A", "has space", "x" * 33, "-lead", "semi;colon", None, 7]
    )
    def test_a_bad_batch_is_refused(self, bad):
        with pytest.raises(ValueError):
            er.catalog_tag(bad)

    @pytest.mark.parametrize("given", ["Q42", "wikidata:Q42", " Q42 "])
    def test_a_public_id_is_normalised(self, given):
        assert er.public_ref(given) == "wikidata:Q42"

    @pytest.mark.parametrize(
        "bad", ["", "42", "Q0", "Q-1", "wikidata:42", "bl:person:golf:x", "Q42; drop", None]
    )
    def test_anything_else_is_not_a_public_id(self, bad):
        with pytest.raises(ValueError):
            er.public_ref(bad)


# -------------------------------------------------------------------- planner


class TestPlanHappyPath:
    def test_a_public_item_and_one_of_our_own(self):
        p = plan(
            [
                public("Viktor Hovland", 56184515, names=["Viktor Hovland", "V. Hovland"]),
                own(
                    "Lexi Stephens",
                    scope="the voice season 30",
                    typed_by="a show-and-season pattern",
                    group="the voice season 30 | entertainment",
                    first_markets=[70001, 70002],
                ),
            ]
        )
        assert [e.ref for e in p.create] == [
            "wikidata:Q56184515",
            "bl:person:the voice season 30:lexi stephens",
        ]
        hovland, lexi = p.create
        assert hovland.names == ["Viktor Hovland", "V. Hovland"] and hovland.provisional is False
        assert lexi.provisional is True
        assert lexi.metadata == {
            "provisional": True,
            "scope": "the voice season 30",
            "typed_by": "a show-and-season pattern",
            "group": "the voice season 30 | entertainment",
            "first_markets": [70001, 70002],
        }
        assert p.skipped == [] and p.names_dropped == []
        assert p.summary()["entities_to_make"] == 2 and p.summary()["names_to_make"] == 3

    def test_names_are_one_per_normalised_form_main_name_first(self):
        p = plan([public("São Paulo", 1, kind="place", names=["Sao Paulo", "SÃO PAULO", "Sampa"])])
        assert p.create[0].names == ["São Paulo", "Sampa"]

    def test_first_markets_is_capped(self):
        p = plan([own("Ian Holt", first_markets=list(range(40)))])
        assert p.create[0].metadata["first_markets"] == list(range(10))

    def test_an_empty_file_is_a_result_and_says_so(self):
        s = plan([]).summary()
        assert s == {
            "rows_read": 0,
            "entities_to_make": 0,
            "names_to_make": 0,
            "entities_without_a_name": 0,
            "rows_skipped": 0,
            "rows_skipped_by_reason": {},
            "names_dropped": 0,
            "names_dropped_by_reason": {},
        }


class TestPlanRefusesBadRows:
    @pytest.mark.parametrize(
        "row,why",
        [
            ("not a dict", "not an object"),
            ({"kind": "wizard", "name": "X Y", "ref": "wikidata:Q1"}, "catalog kind"),
            ({"kind": "seed_diag", "name": "X Y", "ref": "wikidata:Q1"}, "catalog kind"),
            ({"kind": "person", "name": "  ", "ref": "wikidata:Q1"}, "no name"),
            ({"kind": "person", "name": "!!!", "ref": "wikidata:Q1"}, "no name"),
            ({"kind": "person", "name": "X Y"}, "no ref"),
            ({"kind": "person", "name": "X Y", "ref": "wikidata:Q" + "1" * 200}, "no ref"),
            ({"kind": "person", "name": "X Y", "ref": "bl:person:golf:x y"}, "public item needs"),
            (
                {"kind": "person", "name": "X Y", "ref": "wikidata:Q1", "provisional": True},
                "of our own needs",
            ),
            ({"kind": "person", "name": "X Y", "ref": "Q1"}, "public item needs"),
            ({"kind": "person", "name": "X Y", "ref": "wikidata:Q1", "names": "X Y"}, "not a list"),
        ],
    )
    def test_each_kind_of_bad_row_is_skipped_with_its_reason(self, row, why):
        p = plan([row, public("Fine Row", 9)])
        assert [e.name for e in p.create] == ["Fine Row"]
        assert p.skipped[0]["why"] == er.SKIP_INVALID and why in p.skipped[0]["detail"]

    def test_the_same_ref_twice_loads_once(self):
        p = plan([public("Ann Wagner", 5), public("Ann L. Wagner", 5)])
        assert [e.name for e in p.create] == ["Ann Wagner"]
        assert p.skipped == [
            {"why": er.SKIP_DUPLICATE, "ref": "wikidata:Q5", "name": "Ann L. Wagner"}
        ]

    def test_one_bad_row_never_wipes_the_file(self):
        rows = [public(f"Person {i} Name", i) for i in range(1, 30)]
        rows.insert(7, {"kind": "person"})
        rows.insert(19, None)
        p = plan(rows)
        assert len(p.create) == 29 and len(p.skipped) == 2


def registry_after(p, start_id=1000):
    """The registry state a real load of ``p`` would leave, as the planner sees it."""
    holders, loaded = {}, set()
    for offset, e in enumerate(p.create):
        loaded.add((e.kind, e.ref))
        for name in e.names:
            holders.setdefault(er.normalize_alias(name), []).append(
                er.Holder(start_id + offset, e.kind, e.ref)
            )
    return holders, loaded


class TestPlanIsIdempotent:
    def test_the_same_file_twice_makes_nothing_the_second_time(self):
        rows = [
            public("Viktor Hovland", 1, names=["Viktor Hovland", "V. Hovland"]),
            public("Arsenal F.C.", 2, kind="team", names=["Arsenal F.C.", "Arsenal"]),
            own("Lexi Stephens", scope="the voice season 30"),
            public("The Dreamed Adventure", 3, kind="creative_work"),
        ]
        first = plan(rows)
        assert len(first.create) == 4
        holders, loaded = registry_after(first)
        second = plan(rows, holders, loaded)
        assert second.create == [] and second.names_dropped == []
        assert {s["why"] for s in second.skipped} == {er.SKIP_LOADED}
        assert second.summary()["entities_to_make"] == 0 and second.summary()["names_to_make"] == 0

    TEAM = public("Arsenal F.C.", 9617, kind="team", names=["Arsenal F.C.", "Arsenal"])
    WORK = public("Arsenal", 1, kind="creative_work")

    @pytest.mark.parametrize("order", ["team first", "work first"])
    def test_a_shared_name_stays_blocked_on_a_retry_in_either_order(self, order):
        """The first run loads the team WITHOUT the short name the work also claims,
        and skips the work. A retry must not hand that name to the work: nobody
        ruled on it, the registry just no longer shows the clash."""
        rows = [self.TEAM, self.WORK] if order == "team first" else [self.WORK, self.TEAM]
        first = plan(rows)
        assert [(e.name, e.names) for e in first.create] == [("Arsenal F.C.", ["Arsenal F.C."])]
        assert [s["why"] for s in first.skipped] == [er.SKIP_IN_FILE]
        holders, loaded = registry_after(first)
        assert resolves(holders, "Arsenal") is None

        second = plan(rows, holders, loaded)
        assert second.create == [] and second.names_dropped == []
        assert second.summary()["entities_to_make"] == 0 and second.summary()["names_to_make"] == 0
        assert sorted(s["why"] for s in second.skipped) == [er.SKIP_LOADED, er.SKIP_IN_FILE]
        work = next(s for s in second.skipped if s["why"] == er.SKIP_IN_FILE)
        assert work["name"] == "Arsenal" and work["refs"] == ["wikidata:Q1", "wikidata:Q9617"]
        after, _ = registry_after(second)
        assert after == {}  # the repeat adds no holder of any name
        assert resolves(holders, "Arsenal") is None  # and the shared name resolves no differently

    @pytest.mark.parametrize("start", ["an empty registry", "a registry with holders"])
    def test_no_ordering_of_a_file_adds_anything_on_a_second_pass(self, start):
        pool = TestNothingThatResolvesTodayStopsResolving.POOL
        registry = (
            {}
            if start == "an empty registry"
            else TestNothingThatResolvesTodayStopsResolving.REGISTRY
        )
        checked = 0
        for size in (2, 3, 4, len(pool)):
            for rows in itertools.islice(itertools.permutations(pool, size), 300):
                first = plan(list(rows), registry)
                made, loaded = registry_after(first)
                state = {k: list(v) for k, v in registry.items()}
                for norm, holders in made.items():
                    state.setdefault(norm, []).extend(holders)
                names = {er.normalize_alias(n) for r in rows for n in r.get("names") or [r["name"]]}
                before = {n: resolves(state, n) for n in names}

                second = plan(list(rows), state, loaded)
                assert second.create == [], [r["name"] for r in rows]
                assert second.names_dropped == []
                # nothing was added, so every name of the file resolves as it did
                again, _ = registry_after(second)
                assert again == {} and {n: resolves(state, n) for n in names} == before
                checked += 1
        assert checked > 900

    def test_a_file_that_grew_loads_only_the_new_rows(self):
        first = plan([public("Viktor Hovland", 1)])
        holders, loaded = registry_after(first)
        second = plan([public("Viktor Hovland", 1), public("Ludvig Aberg", 2)], holders, loaded)
        assert [e.name for e in second.create] == ["Ludvig Aberg"]


class TestPlanNameCollisionGuard:
    """A name an entity already carries is not loaded: it would make the name unresolved."""

    TEAM_GEORGIA = {"georgia": [er.Holder(11, "team", None)]}

    def test_a_place_does_not_take_a_teams_name(self):
        p = plan([public("Georgia", 230, kind="place")], self.TEAM_GEORGIA)
        assert p.create == []
        assert p.skipped == [
            {
                "why": er.SKIP_OTHER_KIND,
                "ref": "wikidata:Q230",
                "kind": "place",
                "name": "Georgia",
                "held_by": [(11, "team")],
            }
        ]

    def test_only_the_shared_name_is_dropped_when_it_is_not_the_main_one(self):
        p = plan(
            [
                public(
                    "Georgia Bulldogs football",
                    7,
                    kind="team",
                    names=["Georgia Bulldogs football", "Georgia"],
                )
            ],
            {"georgia": [er.Holder(11, "place", "wikidata:Q230")]},
        )
        assert p.create[0].names == ["Georgia Bulldogs football"]
        assert [(d["name"], d["why"]) for d in p.names_dropped] == [("Georgia", er.SKIP_OTHER_KIND)]

    def test_the_guard_reads_the_normalised_name(self):
        p = plan([public("GEORGIA.", 230, kind="place")], self.TEAM_GEORGIA)
        assert p.create == [] and p.skipped[0]["why"] == er.SKIP_OTHER_KIND

    def test_a_namesake_of_the_same_kind_is_reported_apart(self):
        # the registry already has a golfer of this name under the seed's own ref:
        # a person rules whether to promote it, the loader does not make a second
        holders = {"viktor hovland": [er.Holder(31, "person", "person:golf_pga:viktor hovland")]}
        p = plan([public("Viktor Hovland", 56184515)], holders)
        assert p.create == []
        assert p.skipped[0]["why"] == er.SKIP_SAME_KIND and p.skipped[0]["held_by"] == [
            (31, "person")
        ]

    def test_two_rows_of_the_file_sharing_a_main_name_both_wait(self):
        p = plan(
            [public("Ink", 1, kind="creative_work"), own("Ink", kind="creative_work", scope="film")]
        )
        assert p.create == []
        assert {s["why"] for s in p.skipped} == {er.SKIP_IN_FILE}
        assert all(s["refs"] == ["bl:creative_work:film:ink", "wikidata:Q1"] for s in p.skipped)

    def test_two_rows_sharing_only_a_second_name_keep_their_own(self):
        p = plan(
            [
                public(
                    "Sergio García Fernández", 1, names=["Sergio García Fernández", "Sergio Garcia"]
                ),
                public("Sergio García Dols", 2, names=["Sergio García Dols", "Sergio Garcia"]),
            ]
        )
        assert [e.names for e in p.create] == [["Sergio García Fernández"], ["Sergio García Dols"]]
        assert [d["why"] for d in p.names_dropped] == [er.SKIP_IN_FILE, er.SKIP_IN_FILE]

    def test_a_row_already_loaded_still_claims_its_name_inside_the_file(self):
        loaded = {("person", "wikidata:Q1")}
        holders = {"ann wagner": [er.Holder(5, "person", "wikidata:Q1")]}
        p = plan([public("Ann Wagner", 1), public("Ann Wagner", 2)], holders, loaded)
        assert p.create == []
        assert [s["why"] for s in p.skipped] == [er.SKIP_LOADED, er.SKIP_IN_FILE]


def resolves(registry, name):
    """``resolve_aliases`` with ``ambiguous_names``: one holder or nothing."""
    ids = {h.entity_id for h in registry.get(er.normalize_alias(name), [])}
    return next(iter(ids)) if len(ids) == 1 else None


class TestNothingThatResolvesTodayStopsResolving:
    """The invariant behind the guard, checked on many files against one registry."""

    REGISTRY = {
        "georgia": [er.Holder(11, "team", None)],
        "arsenal": [er.Holder(12, "team", None)],
        "viktor hovland": [er.Holder(31, "person", "person:golf_pga:viktor hovland")],
        "pga championship": [er.Holder(41, "competition", "kalshi:KXPGA")],
        "jordan": [
            er.Holder(51, "person", "person:mma:jordan"),
            er.Holder(52, "team", None),
        ],  # already ambiguous
    }
    POOL = [
        public("Georgia", 230, kind="place"),
        public("Arsenal F.C.", 9617, kind="team", names=["Arsenal F.C.", "Arsenal"]),
        public("Arsenal", 1, kind="creative_work"),
        public("Viktor Hovland", 56184515),
        public("PGA Championship", 2, kind="competition"),
        public("Jordan", 810, kind="place"),
        public("Ludvig Aberg", 3),
        own("Ian Holt"),
        own("Ian Holt", scope="tennis"),
        public("Ink", 4, kind="creative_work"),
        own("Ink", kind="creative_work", scope="film"),
        public(GEORGE, 5),
    ]

    def test_every_name_that_resolved_still_resolves_to_the_same_entity(self):
        before = {name: resolves(self.REGISTRY, name) for name in self.REGISTRY}
        checked = 0
        for size in (1, 2, 3, 5, len(self.POOL)):
            for rows in itertools.islice(itertools.permutations(self.POOL, size), 400):
                p = plan(list(rows), self.REGISTRY)
                after = {k: list(v) for k, v in self.REGISTRY.items()}
                made, _ = registry_after(p)
                for norm, holders in made.items():
                    after.setdefault(norm, []).extend(holders)
                for name, entity in before.items():
                    assert resolves(after, name) == entity, (name, [r["name"] for r in rows])
                # and nothing the load made is itself born ambiguous
                for norm in made:
                    assert len({h.entity_id for h in after[norm]}) == 1, norm
                checked += 1
        assert checked > 1000


class TestMustNotList:
    """#13897: "A must-not list is honored: the first entry is George Russell"."""

    def test_the_list_holds_george_russell(self):
        assert "george russell" in er.MUST_NOT_LINK_BY_NAME

    @pytest.mark.parametrize(
        "written",
        [GEORGE, "george russell", "GEORGE RUSSELL", "George  Russell.", "Geórge Russell"],
    )
    def test_a_row_named_george_russell_is_never_loaded(self, written):
        p = plan([public(written, 3046487)])
        assert p.create == []
        assert p.skipped[0]["why"] == er.SKIP_MUST_NOT

    def test_neither_the_driver_nor_the_musician_is_loaded(self):
        p = plan([public(GEORGE, 3046487), public(GEORGE, 1508056), own(GEORGE, scope="formula1")])
        assert p.create == []
        assert [s["why"] for s in p.skipped] == [er.SKIP_MUST_NOT] * 3

    def test_it_is_dropped_as_a_second_name_and_the_entity_keeps_its_own(self):
        p = plan(
            [public("George William Russell", 3046487, names=["George William Russell", GEORGE])]
        )
        assert p.create[0].names == ["George William Russell"]
        assert p.names_dropped == [
            {"why": er.SKIP_MUST_NOT, "ref": "wikidata:Q3046487", "kind": "person", "name": GEORGE}
        ]

    def test_the_must_not_reason_wins_over_a_collision(self):
        holders = {"george russell": [er.Holder(77, "person", "person:formula1:george russell")]}
        p = plan([public(GEORGE, 3046487)], holders)
        assert p.skipped[0]["why"] == er.SKIP_MUST_NOT

    def test_no_file_however_ordered_puts_the_name_in_the_registry(self):
        pool = TestNothingThatResolvesTodayStopsResolving.POOL + [
            public("George William Russell", 6, names=["George William Russell", GEORGE]),
            public(GEORGE, 7, kind="creative_work"),
        ]
        for rows in itertools.islice(itertools.permutations(pool, 6), 600):
            p = plan(list(rows), TestNothingThatResolvesTodayStopsResolving.REGISTRY)
            for entity in p.create:
                assert all(
                    er.normalize_alias(n) not in er.MUST_NOT_LINK_BY_NAME for n in entity.names
                )

    async def test_promote_does_not_add_it_either(self):
        session = ScriptedSession(
            [
                own_row(ref="bl:person:formula1:g russell"),
                Result(scalar=None),
                Result(rows=[]),  # no same-name copies
                Result(rows=[]),
            ]
        )
        out = await er.promote(
            session, 8, "Q3046487", batch="b1", names=[GEORGE, "G. Russell"], dry_run=True
        )
        assert out["names_to_add"] == ["G. Russell"]
        assert out["names_dropped"] == [{"name": GEORGE, "why": er.SKIP_MUST_NOT}]


# ----------------------------------------------------------- what gets written


class TestStatements:
    TAG = "cu13903:b1"

    def entities(self):
        return plan(
            [
                public("Viktor Hovland", 1, names=["Viktor Hovland", "V. Hovland"]),
                own("Ian Holt", first_markets=[5]),
            ]
        ).create

    def test_the_entity_insert_needs_the_unique_index_and_does_nothing_on_conflict(self):
        text = sql(er._entity_insert(self.entities(), self.TAG))
        assert "INSERT INTO entities" in text
        assert "ON CONFLICT (kind, external_ref) WHERE external_ref IS NOT NULL DO NOTHING" in text
        assert "RETURNING entities.id, entities.kind, entities.external_ref" in text

    def test_every_entity_carries_the_undo_tag_and_its_own_confidence(self):
        stmt = er._entity_insert(self.entities(), self.TAG)
        params = stmt.compile(dialect=postgresql.dialect()).params
        metadata = [v for k, v in params.items() if k.startswith("entity_metadata")]
        assert all(m["loaded_by"] == self.TAG for m in metadata) and len(metadata) == 2
        assert sorted(v for k, v in params.items() if k.startswith("confidence")) == [0.7, 1.0]
        assert sorted(m["provisional"] for m in metadata) == [False, True]

    def test_names_carry_the_tag_as_their_source_and_rank_below_a_public_item(self):
        made = {("person", "wikidata:Q1"): 501, ("person", "bl:person:golf:ian holt"): 502}
        stmt = er._alias_insert(made, self.entities(), self.TAG)
        text = sql(stmt)
        assert (
            "INSERT INTO entity_aliases" in text
            and "ON CONFLICT ON CONSTRAINT uq_entity_alias_norm_type_source DO NOTHING" in text
        )
        params = stmt.compile(dialect=postgresql.dialect()).params
        rows = {}
        for key, value in params.items():
            column, _, index = key.rpartition("_m")
            rows.setdefault(index, {})[column] = value
        got = sorted(
            (
                r["entity_id"],
                r["alias"],
                r["alias_norm"],
                r["alias_type"],
                r["source"],
                r["confidence"],
            )
            for r in rows.values()
        )
        assert got == [
            (501, "V. Hovland", "v hovland", "common_name", self.TAG, 0.9),
            (501, "Viktor Hovland", "viktor hovland", "canonical", self.TAG, 1.0),
            (502, "Ian Holt", "ian holt", "canonical", self.TAG, 0.7),
        ]

    def test_names_are_written_only_for_entities_this_run_made(self):
        # the other run that won the insert owns that entity's names
        stmt = er._alias_insert({("person", "wikidata:Q1"): 501}, self.entities(), self.TAG)
        params = stmt.compile(dialect=postgresql.dialect()).params
        assert {v for k, v in params.items() if k.startswith("entity_id")} == {501}
        assert er._alias_insert({}, self.entities(), self.TAG) is None

    def test_the_alias_writer_and_the_read_path_share_one_normaliser(self):
        import inspect

        assert "normalize_alias(" in inspect.getsource(er._alias_insert)
        assert "normalize_alias(" in inspect.getsource(er.plan_catalog_load)


class Result:
    """A canned answer to one ``session.execute``."""

    def __init__(self, rows=(), scalar=None, rowcount=0):
        self._rows, self._scalar, self.rowcount = list(rows), scalar, rowcount

    def __iter__(self):
        return iter(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._scalar

    def scalar_one(self):
        return self._scalar

    def scalars(self):
        return Scalars([row[0] if isinstance(row, tuple) else row for row in self._rows])


class Scalars(list):
    def all(self):
        return list(self)


class ScriptedSession:
    """Answers ``execute`` from a script, and remembers what it was asked to write."""

    def __init__(self, script=()):
        self.script, self.statements, self.commits, self.rollbacks = list(script), [], 0, 0

    async def execute(self, stmt, *args, **kwargs):
        self.statements.append(stmt)
        return self.script.pop(0) if self.script else Result()

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    def writes(self):
        return [s for s in self.statements if sql(s).split()[0] in {"INSERT", "UPDATE", "DELETE"}]


class TestApplyPlan:
    async def test_entities_then_names_one_commit_a_batch(self, monkeypatch):
        monkeypatch.setattr(er, "_WRITE_CHUNK", 2)
        p = plan([public(f"Person Number {i}", i) for i in range(1, 6)])
        session = ScriptedSession(
            [
                Result(rows=[(1, "person", "wikidata:Q1"), (2, "person", "wikidata:Q2")]),
                Result(rowcount=2),
                Result(rows=[(3, "person", "wikidata:Q3")]),
                Result(rowcount=1),  # Q4 was made by another run
                Result(rows=[(5, "person", "wikidata:Q5")]),
                Result(rowcount=1),
            ]
        )
        stats = await er._apply_catalog_plan(session, p, "cu13903:b1")
        assert stats == {"entities_made": 4, "names_made": 4, "entities_made_by_another_run": 1}
        assert session.commits == 3
        kinds = [sql(s).split()[2] for s in session.statements]
        assert kinds == ["entities", "entity_aliases"] * 3

    async def test_a_batch_that_made_nothing_writes_no_names(self):
        session = ScriptedSession([Result(rows=[])])
        stats = await er._apply_catalog_plan(session, plan([public("Ann Wagner", 1)]), "cu13903:b1")
        assert stats["entities_made"] == 0 and len(session.statements) == 1 and session.commits == 1


def write_catalog(tmp_path, rows, name="catalog.jsonl"):
    path = tmp_path / name
    text = "\n".join(json.dumps(r) for r in rows) + "\n\n"
    if name.endswith(".gz"):
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(text)
    else:
        path.write_text(text, encoding="utf-8")
    return str(path)


class TestSeedFromCatalog:
    ROWS = [
        public("Viktor Hovland", 1, names=["Viktor Hovland", "V. Hovland"]),
        public("Georgia", 230, kind="place"),
        public(GEORGE, 3046487),
        {"kind": "wizard", "name": "Nope", "ref": "wikidata:Q9"},
    ]

    @pytest.mark.parametrize("name", ["catalog.jsonl", "catalog.jsonl.gz"])
    def test_a_file_reads_the_same_plain_or_gzipped(self, tmp_path, name):
        assert er.read_catalog(write_catalog(tmp_path, self.ROWS, name)) == self.ROWS

    async def test_dry_run_is_the_default_and_writes_nothing(self, tmp_path):
        session = ScriptedSession([Result(rows=[("georgia", 11, "team", None)]), Result(rows=[])])
        out = await er.seed_from_catalog(session, write_catalog(tmp_path, self.ROWS), batch="b1")
        assert out["dry_run"] is True and out["batch"] == "cu13903:b1"
        assert session.writes() == [] and session.commits == 0
        assert out["rows_read"] == 4 and out["entities_to_make"] == 1 and out["names_to_make"] == 2
        assert out["entities_made"] == 0 and out["names_made"] == 0
        assert out["rows_skipped_by_reason"] == {
            er.SKIP_INVALID: 1,
            er.SKIP_MUST_NOT: 1,
            er.SKIP_OTHER_KIND: 1,
        }
        assert {s["name"] for s in out["skipped_sample"] if "name" in s} == {"Georgia", GEORGE}

    async def test_the_snapshot_asks_only_for_the_files_own_names_and_refs(self, tmp_path):
        session = ScriptedSession()
        await er.seed_from_catalog(session, write_catalog(tmp_path, self.ROWS), batch="b1")
        names_query, refs_query, former_query, unnamed_query = (
            s.compile(dialect=postgresql.dialect()) for s in session.statements
        )
        # one read of the rows a promotion touched, not of the whole table's refs
        assert "entity_metadata ? " in str(former_query)
        # and one read of the entities that no name leads to
        assert "entity_metadata ->> " in str(unnamed_query)
        asked_names = next(v for v in names_query.params.values() if isinstance(v, list))
        asked_refs = next(v for v in refs_query.params.values() if isinstance(v, list))
        assert asked_names == ["george russell", "georgia", "v hovland", "viktor hovland"]
        assert asked_refs == ["wikidata:Q1", "wikidata:Q230", "wikidata:Q3046487"]

    async def test_a_real_run_writes_the_plan_and_reports_what_it_made(self, tmp_path):
        session = ScriptedSession(
            [
                Result(rows=[("georgia", 11, "team", None)]),
                Result(rows=[]),
                Result(rows=[]),  # no promoted rows
                Result(rows=[]),  # no entity without a name
                Result(rows=[(900, "person", "wikidata:Q1")]),
                Result(rowcount=2),
            ]
        )
        out = await er.seed_from_catalog(
            session, write_catalog(tmp_path, self.ROWS), batch="b1", dry_run=False
        )
        assert out["dry_run"] is False and out["entities_made"] == 1 and out["names_made"] == 2
        assert [sql(s).split()[2] for s in session.writes()] == ["entities", "entity_aliases"]
        assert session.commits == 1

    async def test_a_second_run_over_what_the_first_left_makes_nothing(self, tmp_path):
        # the registry now holds Hovland under the ref the first run wrote
        session = ScriptedSession(
            [
                Result(
                    rows=[
                        ("georgia", 11, "team", None),
                        ("viktor hovland", 900, "person", "wikidata:Q1"),
                        ("v hovland", 900, "person", "wikidata:Q1"),
                    ]
                ),
                Result(rows=[("person", "wikidata:Q1")]),
            ]
        )
        out = await er.seed_from_catalog(
            session, write_catalog(tmp_path, self.ROWS), batch="b2", dry_run=False
        )
        assert out["entities_to_make"] == 0 and out["entities_made"] == 0 and out["names_made"] == 0
        assert session.writes() == []
        assert out["rows_skipped_by_reason"][er.SKIP_LOADED] == 1

    async def test_a_row_promoted_since_it_was_loaded_counts_as_loaded(self, tmp_path):
        """The file knows the entity by the ref it was loaded under. After a
        promotion that ref sits in ``former_refs``: same entity, already there."""
        rows = [own("Lexi Stephens", scope="the voice season 30")]
        ref = rows[0]["ref"]
        session = ScriptedSession(
            [
                Result(rows=[("lexi stephens", 900, "person", "wikidata:Q77")]),
                Result(rows=[]),  # nobody holds the old ref now
                Result(rows=[("person", [ref]), ("person", ["bl:person:golf:someone else"])]),
            ]
        )
        out = await er.seed_from_catalog(
            session, write_catalog(tmp_path, rows), batch="b3", dry_run=False
        )
        assert out["entities_to_make"] == 0 and session.writes() == []
        assert out["rows_skipped_by_reason"] == {er.SKIP_LOADED: 1}

    async def test_a_bad_batch_is_refused_before_the_file_is_opened(self, tmp_path):
        with pytest.raises(ValueError):
            await er.seed_from_catalog(
                ScriptedSession(), str(tmp_path / "missing.jsonl"), batch="Not OK"
            )


# -------------------------------------------------------------------- promote


def own_row(
    entity_id=8,
    ref="bl:person:golf:viktor hovland",
    metadata=None,
    kind="person",
    confidence=0.7,
    name="Viktor Hovland",
    sport_key=None,
):
    md = metadata if metadata is not None else {"provisional": True, "loaded_by": "cu13903:b1"}
    return Result(rows=[(entity_id, kind, ref, md, confidence, name, sport_key)])


class TestPromote:
    async def test_a_missing_entity(self):
        out = await er.promote(ScriptedSession([Result(rows=[])]), 8, "Q1", batch="b2")
        assert out["status"] == "not_found"

    async def test_promoting_twice_is_a_no_op(self):
        session = ScriptedSession([own_row(ref="wikidata:Q1")])
        out = await er.promote(session, 8, "Q1", batch="b2", dry_run=False)
        assert (
            out["status"] == "already_promoted" and session.writes() == [] and session.commits == 0
        )

    async def test_an_entity_that_holds_another_public_id_is_refused(self):
        session = ScriptedSession([own_row(ref="wikidata:Q2")])
        out = await er.promote(session, 8, "Q1", batch="b2", dry_run=False)
        assert out["status"] == "refused" and session.writes() == []

    async def test_a_public_id_another_row_holds_is_a_conflict_not_a_join(self):
        session = ScriptedSession([own_row(), Result(scalar=44)])
        out = await er.promote(session, 8, "Q1", batch="b2", dry_run=False)
        assert out == {
            "entity_id": 8,
            "public_ref": "wikidata:Q1",
            "dry_run": False,
            "status": "conflict",
            "held_by": 44,
        }
        assert session.writes() == [] and session.commits == 0

    async def test_a_marker_row_is_not_promotable(self):
        session = ScriptedSession([own_row(kind="seed_diag", ref="seed_diag:catalog")])
        assert (await er.promote(session, 8, "Q1", batch="b2", dry_run=False))[
            "status"
        ] == "refused"

    async def test_dry_run_is_the_default_and_only_decides(self):
        session = ScriptedSession([own_row(), Result(scalar=None), Result(), Result(rows=[])])
        out = await er.promote(
            session, 8, "wikidata:Q56184515", batch="b2", names=["Viktor Hovland", "V. Hovland"]
        )
        assert out["status"] == "would_promote" and out["dry_run"] is True
        assert out["former_ref"] == "bl:person:golf:viktor hovland"
        assert out["names_to_add"] == ["Viktor Hovland", "V. Hovland"]
        assert session.writes() == [] and session.commits == 0

    async def test_a_real_promotion_keeps_the_row_and_remembers_its_old_ref(self):
        session = ScriptedSession(
            [
                own_row(metadata={"provisional": True, "loaded_by": "cu13903:b1", "scope": "golf"}),
                Result(scalar=None),
                Result(rows=[]),  # no same-name copies
                Result(rows=[("hovland", 60, "place", None)]),  # a place already carries "Hovland"
                Result(),
                Result(rowcount=1),
            ]
        )
        out = await er.promote(
            session, 8, "Q56184515", batch="b2", names=["V. Hovland", "Hovland"], dry_run=False
        )
        assert out["status"] == "promoted" and out["names_added"] == 1
        assert out["names_dropped"] == [{"name": "Hovland", "why": er.SKIP_OTHER_KIND}]
        update_stmt, alias_stmt = session.writes()
        text = sql(update_stmt)
        assert text.startswith("UPDATE entities SET") and "WHERE entities.id =" in text
        assert "id=" not in text.split("WHERE")[0].replace(
            "entities.id", ""
        )  # the row's id is never set
        params = update_stmt.compile(dialect=postgresql.dialect()).params
        assert params["external_ref"] == "wikidata:Q56184515" and params["confidence"] == 1.0
        assert params["entity_metadata"] == {
            "provisional": False,
            "loaded_by": "cu13903:b1",
            "scope": "golf",
            "former_refs": ["bl:person:golf:viktor hovland"],
            "former_confidence": 0.7,
            "promoted_by": "cu13903:b2",
        }
        alias_params = alias_stmt.compile(dialect=postgresql.dialect()).params
        assert alias_params["alias"] == "V. Hovland" and alias_params["source"] == "cu13903:b2"
        assert session.commits == 1

    async def test_a_name_the_entity_already_carries_is_neither_added_nor_a_collision(self):
        session = ScriptedSession(
            [
                own_row(),
                Result(scalar=None),
                Result(rows=[]),  # no same-name copies
                Result(rows=[("viktor hovland", 8, "person", "bl:person:golf:viktor hovland")]),
            ]
        )
        out = await er.promote(session, 8, "Q1", batch="b2", names=["Viktor Hovland", "V. Hovland"])
        assert out["names_to_add"] == ["V. Hovland"] and out["names_dropped"] == []

    async def test_a_seeded_athlete_can_be_promoted_and_its_confidence_is_remembered(self):
        seeded = own_row(
            ref="person:golf_pga:viktor hovland",
            metadata={"seed_source": "futures"},
            confidence=0.9,
            sport_key="golf_pga",
        )
        session = ScriptedSession([seeded, Result(scalar=None), Result(), Result()])
        out = await er.promote(session, 8, "Q1", batch="b2", dry_run=False)
        assert out["status"] == "promoted"
        assert out["former_ref"] == "person:golf_pga:viktor hovland"
        params = session.writes()[0].compile(dialect=postgresql.dialect()).params
        # so undo can put 0.9 back, not the 0.7 of an entity of our own
        assert params["entity_metadata"]["former_confidence"] == 0.9

    async def test_a_row_with_same_name_copies_in_its_sport_family_waits_for_the_cleanup(self):
        """``canonicalize_entities`` keeps the LOWEST id of such a group and deletes
        the rest: a promotion made first could land on a row it then deletes."""
        copy = own_row(
            entity_id=40,
            ref="person:tennis_wta:ana maric",
            metadata={"seed_source": "events"},
            name="Ana Maric",
            sport_key="tennis_wta",
        )
        session = ScriptedSession([copy, Result(scalar=None), Result(rows=[(12,), (55,)])])
        out = await er.promote(session, 40, "Q1", batch="b2", dry_run=False)
        assert out["status"] == "refused" and out["copies"] == [12, 55]
        assert "cleanup pass" in out["why"]
        assert session.writes() == [] and session.commits == 0
        copies_query = session.statements[2]
        text = sql(copies_query)
        assert "entities.canonical_name = " in text and "split_part(lower(coalesce(" in text
        params = copies_query.compile(dialect=postgresql.dialect()).params
        # the same family the cleanup pass groups by: the first segment of the sport key
        assert "tennis" in params.values() and "Ana Maric" in params.values()
        assert "tennis_wta" not in params.values()

    def test_the_family_rule_is_the_cleanup_passes_own(self):
        import inspect

        assert "split_part(lower(coalesce(sport_key, '')), '_', 1)" in er._FAMILY_SQL
        assert '.split("_", 1)[0]' in inspect.getsource(er.promote)

    @pytest.mark.parametrize("bad", ["hovland", "", "wikidata:", "bl:person:golf:x"])
    async def test_a_bad_public_id_is_refused_before_any_read(self, bad):
        session = ScriptedSession()
        with pytest.raises(ValueError):
            await er.promote(session, 8, bad, batch="b2")
        assert session.statements == []


# ----------------------------------------------------------------------- undo


class TestRemoveBatch:
    def script(self):
        return [
            Result(rows=[(900,), (901,)]),  # entities the batch loaded
            Result(
                rows=[
                    (
                        8,
                        {
                            "provisional": False,
                            "former_refs": ["bl:person:golf:viktor hovland"],
                            "former_confidence": 0.9,
                            "promoted_by": "cu13903:b1",
                            "scope": "golf",
                        },
                    ),
                    (900, {"promoted_by": "cu13903:b1"}),
                ]
            ),  # promoted; 900 is the batch's own
            Result(scalar=3),  # names it added to other entities
        ]

    async def test_dry_run_is_the_default_and_only_counts(self):
        session = ScriptedSession(self.script())
        out = await er.remove_catalog_batch(session, batch="b1")
        assert out == {
            "batch": "cu13903:b1",
            "dry_run": True,
            "entities_loaded_by_batch": 2,
            "names_added_to_other_entities": 3,
            "promotions_by_batch": 1,
            "promotions_not_restored": [],
        }
        assert session.writes() == [] and session.commits == 0

    async def test_it_reads_the_tag_from_the_metadata_and_the_name_source(self):
        session = ScriptedSession(self.script())
        await er.remove_catalog_batch(session, batch="b1")
        loaded, promoted, names, ref_holder = (sql(s) for s in session.statements)
        assert "entities.external_ref = " in ref_holder and "entities.id != " in ref_holder
        assert "entity_metadata ->> " in loaded and "entity_metadata ->> " in promoted
        assert "entity_aliases.source = " in names
        params = [s.compile(dialect=postgresql.dialect()).params for s in session.statements]
        assert "loaded_by" in params[0].values() and "cu13903:b1" in params[0].values()
        assert "promoted_by" in params[1].values() and "cu13903:b1" in params[1].values()

    async def test_a_real_removal_puts_promotions_back_then_deletes(self):
        session = ScriptedSession(self.script())
        out = await er.remove_catalog_batch(session, batch="b1", dry_run=False)
        assert out["removed"] is True and session.commits == 1
        restore, names, entities = session.writes()
        params = restore.compile(dialect=postgresql.dialect()).params
        assert sql(restore).startswith("UPDATE entities")
        assert (
            params["external_ref"] == "bl:person:golf:viktor hovland"
            and params["confidence"] == 0.9
        )
        assert params["entity_metadata"] == {
            "provisional": True,
            "former_refs": [],
            "scope": "golf",
        }
        assert sql(names).startswith("DELETE FROM entity_aliases")
        assert sql(entities).startswith("DELETE FROM entities")
        deleted = next(
            v
            for v in entities.compile(dialect=postgresql.dialect()).params.values()
            if isinstance(v, list)
        )
        assert deleted == [900, 901]

    async def test_a_seeded_row_goes_back_without_the_provisional_mark(self):
        # a seeded athlete never carried the mark: undo must not leave one behind
        script = [
            Result(rows=[]),
            Result(
                rows=[
                    (
                        8,
                        {
                            "seed_source": "futures",
                            "provisional": False,
                            "former_refs": ["person:golf:tomas varga"],
                            "former_confidence": 0.9,
                            "promoted_by": "cu13903:b1",
                        },
                    )
                ]
            ),
            Result(scalar=0),
        ]
        session = ScriptedSession(script)
        await er.remove_catalog_batch(session, batch="b1", dry_run=False)
        params = session.writes()[0].compile(dialect=postgresql.dialect()).params
        assert params["external_ref"] == "person:golf:tomas varga" and params["confidence"] == 0.9
        assert params["entity_metadata"] == {"seed_source": "futures", "former_refs": []}

    @pytest.mark.parametrize("dry_run", [True, False])
    async def test_a_promotion_whose_old_ref_is_taken_is_left_alone_and_reported(self, dry_run):
        """Another row holding the ref would collide on the unique index and stop
        the whole undo. That promotion stays, and the result says so."""
        session = ScriptedSession(self.script() + [Result(scalar=77)])
        out = await er.remove_catalog_batch(session, batch="b1", dry_run=dry_run)
        assert out["promotions_not_restored"] == [
            {"entity_id": 8, "former_ref": "bl:person:golf:viktor hovland", "held_by": 77}
        ]
        writes = [sql(s) for s in session.writes()]
        assert not any(w.startswith("UPDATE entities") for w in writes)
        assert len(writes) == (0 if dry_run else 2)  # the two deletes still run

    async def test_nothing_else_is_ever_deleted(self):
        # an empty batch deletes no entity, and the name delete is pinned to the tag
        session = ScriptedSession([Result(rows=[]), Result(rows=[]), Result(scalar=0)])
        await er.remove_catalog_batch(session, batch="never-loaded", dry_run=False)
        writes = [sql(s) for s in session.writes()]
        assert (
            len(writes) == 1
            and writes[0].startswith("DELETE FROM entity_aliases")
            and "entity_aliases.source = " in writes[0]
        )


# ------------------------------------- the person seeds and a promoted person


class SeedSession:
    """What ``_upsert_person`` touches: it records the rows it is asked to add."""

    def __init__(self):
        self.added = []

    def add(self, obj):
        obj.id = 100 + len(self.added)
        self.added.append(obj)

    async def flush(self):
        return None


class TestSeedPromoteSeedAgainUndo:
    """A promoted athlete's ``person:`` anchor moves to ``former_refs``. The seeds
    dedup on that anchor, so they must still see it: otherwise the same input
    seeded again makes a second row for the same person, the name stops
    resolving, and taking the promotion back collides with the second row."""

    NAME, SPORT = "Tomas Varga", "golf"  # an invented golfer
    ANCHOR = "person:golf:tomas varga"

    async def seed(self, monkeypatch, registry_refs, former_lists):
        """One seed run over the same single input, against the given registry state."""

        async def fake_add_alias(session, entity_id, alias, alias_type, **kw):
            return True

        monkeypatch.setattr(er, "add_alias", fake_add_alias)
        reader = ScriptedSession(
            [Result(rows=[(r,) for r in registry_refs]), Result(rows=[(f,) for f in former_lists])]
        )
        existing = await er._existing_person_refs(reader)
        session = SeedSession()
        created, _ = await er._upsert_person(
            session,
            name=self.NAME,
            sport_id=None,
            sport_key=self.SPORT,
            existing_refs=existing,
            source="seed_persons_futures",
        )
        return created, session.added, reader

    async def test_the_reader_returns_current_and_former_anchors(self):
        reader = ScriptedSession(
            [
                Result(rows=[("wikidata:Q9",), ("person:golf:someone",)]),
                Result(rows=[([self.ANCHOR],), (None,), (["bl:person:golf:x", 7],)]),
            ]
        )
        assert await er._existing_person_refs(reader) == {
            "wikidata:Q9",
            "person:golf:someone",
            self.ANCHOR,
            "bl:person:golf:x",
        }
        former_query = sql(reader.statements[1])
        assert "entity_metadata ? " in former_query and "entities.kind = " in former_query

    @pytest.mark.parametrize("sport", ["golf", "motorsports"])
    async def test_one_stable_entity_through_seed_promote_seed_again_and_undo(
        self, monkeypatch, sport
    ):
        self.SPORT, anchor = sport, f"person:{sport}:tomas varga"
        # 1. the first seed makes the person; the same seed again makes nothing
        created, added, _ = await self.seed(monkeypatch, [], [])
        assert created == 1 and added[0].external_ref == anchor
        entity_id, seeded_metadata = added[0].id, dict(added[0].entity_metadata)
        created, added, _ = await self.seed(monkeypatch, [anchor], [])
        assert created == 0 and added == []

        # 2. promote that row to an unused public id
        promoting = ScriptedSession(
            [
                Result(
                    rows=[(entity_id, "person", anchor, seeded_metadata, 0.9, self.NAME, sport)]
                ),
                Result(scalar=None),
                Result(rows=[]),
            ]
        )
        out = await er.promote(promoting, entity_id, "Q424242", batch="p1", dry_run=False)
        assert out["status"] == "promoted"
        update = promoting.writes()[0].compile(dialect=postgresql.dialect()).params
        promoted_ref, promoted_metadata = update["external_ref"], update["entity_metadata"]
        assert promoted_ref == "wikidata:Q424242" and promoted_metadata["former_refs"] == [anchor]

        # 3. the SAME seed again, against what the registry now holds: still one row
        created, added, _ = await self.seed(
            monkeypatch, [promoted_ref], [promoted_metadata["former_refs"]]
        )
        assert created == 0 and added == [], "a second row was made for a promoted person"

        # 4. undo the promotion: the same entity id gets its anchor back
        undoing = ScriptedSession(
            [Result(rows=[]), Result(rows=[(entity_id, promoted_metadata)]), Result(scalar=0)]
        )
        out = await er.remove_catalog_batch(undoing, batch="p1", dry_run=False)
        assert out["promotions_by_batch"] == 1 and out["promotions_not_restored"] == []
        restore = undoing.writes()[0]
        params = restore.compile(dialect=postgresql.dialect()).params
        assert sql(restore).startswith("UPDATE entities") and entity_id in params.values()
        assert params["external_ref"] == anchor and params["confidence"] == 0.9
        assert params["entity_metadata"] == {**seeded_metadata, "former_refs": []}

        # 5. and the seed after the undo still finds its one row
        created, added, _ = await self.seed(monkeypatch, [anchor], [[]])
        assert created == 0 and added == []

    async def test_without_the_former_anchor_the_seed_would_make_a_second_row(self, monkeypatch):
        # the negative control: this is the state the reader must never report
        created, added, _ = await self.seed(monkeypatch, ["wikidata:Q424242"], [])
        assert created == 1 and added[0].external_ref == self.ANCHOR


# ----------------------------------------------------------------------- task


class TestCatalogTask:
    def test_a_catalog_file_must_sit_under_backend_data(self):
        assert entity_seed.catalog_path("entities/catalog_v1.jsonl.gz").endswith(
            "/data/entities/catalog_v1.jsonl.gz"
        )
        for bad in [
            "../app/config.py",
            "/etc/passwd",
            "entities/../../.env",
            "../data_other/x.jsonl",
        ]:
            with pytest.raises(ValueError):
                entity_seed.catalog_path(bad)

    def test_only_a_catalog_file_type_is_read(self):
        for bad in ["entities/catalog.json", "entities/catalog.py", "entities"]:
            with pytest.raises(ValueError):
                entity_seed.catalog_path(bad)

    async def test_the_task_is_a_dry_run_unless_told_otherwise(self, monkeypatch):
        seen, markers = {}, []

        @asynccontextmanager
        async def _session(**kwargs):
            yield ScriptedSession()

        async def _counts(session):
            return {"entities_total": 5}

        async def _seed(session, path, *, batch, dry_run=True):
            seen.update(path=path, batch=batch, dry_run=dry_run)
            return {"dry_run": dry_run, "entities_to_make": 2}

        async def _marker(session, ref, payload):
            markers.append((ref, payload["ok"]))

        monkeypatch.setattr(entity_seed, "get_task_session", _session)
        monkeypatch.setattr(entity_seed, "_write_seed_marker", _marker)
        monkeypatch.setattr(er, "registry_counts", _counts)
        monkeypatch.setattr(er, "seed_from_catalog", _seed)

        out = await entity_seed.seed_catalog_impl("entities/catalog_v1.jsonl.gz", "b1")
        assert (
            seen["dry_run"] is True
            and seen["batch"] == "b1"
            and seen["path"].endswith("catalog_v1.jsonl.gz")
        )
        assert (
            out["ok"] is True
            and out["before"] == {"entities_total": 5}
            and out["entities_to_make"] == 2
        )
        assert markers == [("seed_diag:catalog", True)]

        markers.clear()
        await entity_seed.seed_catalog_impl(
            "entities/catalog_v1.jsonl.gz", "b1", write_marker=False
        )
        assert markers == []

    async def test_a_failure_is_rolled_back_recorded_and_raised(self, monkeypatch):
        session, markers = ScriptedSession(), []

        @asynccontextmanager
        async def _session(**kwargs):
            yield session

        async def _counts(s):
            return {}

        async def _seed(s, path, *, batch, dry_run=True):
            raise RuntimeError("the file is not there")

        async def _marker(s, ref, payload):
            markers.append((ref, payload["ok"], "the file is not there" in payload["error"]))

        monkeypatch.setattr(entity_seed, "get_task_session", _session)
        monkeypatch.setattr(entity_seed, "_write_seed_marker", _marker)
        monkeypatch.setattr(er, "registry_counts", _counts)
        monkeypatch.setattr(er, "seed_from_catalog", _seed)
        with pytest.raises(RuntimeError):
            await entity_seed.seed_catalog_impl("entities/catalog_v1.jsonl.gz", "b1")
        assert session.rollbacks == 1 and markers == [("seed_diag:catalog", False, True)]

    def test_it_is_not_scheduled_and_no_route_exposes_it(self):
        # a real load is the owner's line: nothing may run it by itself
        import pathlib

        import app

        root = pathlib.Path(app.__file__).parent
        for path in [root / "tasks" / "__init__.py", *sorted((root / "routes").glob("*.py"))]:
            assert "seed_catalog_impl" not in path.read_text(encoding="utf-8"), path.name

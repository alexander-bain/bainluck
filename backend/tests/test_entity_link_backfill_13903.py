"""#13903, step 5 — the offline backfill of graded market-and-entity ties.

``backfill_entity_links`` reads a file of ties (market, entity reference, kind,
title or option) and writes each market's entity ids under one key of its
metadata. These tests pin what it must never do:

* write anything on a dry run, which is the default everywhere;
* overwrite another batch's ties, a legacy-shaped metadata value, or any other
  key of the market (the enrichment's profile sits beside this key);
* touch ``updated_at``: 21,000 markets would look changed to everything that
  watches it;
* tie a market to an entity that is not in the registry, or to one of another
  kind than the file says;
* leave anything behind after an undo.

The decision is a pure function, so these run with no database; the statements
are compiled for Postgres and read.
"""

import gzip
import json
import pathlib
from contextlib import asynccontextmanager

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB

import app.tasks.entity_seed as entity_seed
from app.services import entity_link_backfill as lb
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY

TAG = "cu13903:b1"
OBJECT, NULL = lb.MarketState("object"), lb.MarketState(None)
ENTITIES = {
    ("person", "wikidata:Q1"): 101,
    ("team", "bl:team:basketball:madeup state"): 102,
    ("place", "wikidata:Q230"): 103,
}
KINDS = {
    "wikidata:Q1": {"person"},
    "bl:team:basketball:madeup state": {"team"},
    "wikidata:Q230": {"place"},
}


def link(market_id, ref="wikidata:Q1", kind="person", role="option", **extra):
    return {
        "market_id": market_id,
        "ref": ref,
        "kind": kind,
        "role": role,
        "name": "x",
        "how": "linked by rule",
        **extra,
    }


def plan(rows, markets=None, entities=ENTITIES, kinds=KINDS, tag=TAG):
    markets = (
        {
            m: OBJECT
            for m in {
                r["market_id"]
                for r in rows
                if isinstance(r, dict) and isinstance(r.get("market_id"), int)
            }
        }
        if markets is None
        else markets
    )
    return lb.plan_link_backfill(
        rows, entity_ids=entities, kinds_by_ref=kinds, markets=markets, tag=tag
    )


def sql(stmt):
    return " ".join(str(stmt.compile(dialect=postgresql.dialect())).split())


def params(stmt):
    return stmt.compile(dialect=postgresql.dialect()).params


class TestPlan:
    def test_a_markets_ties_are_ids_title_apart_from_options_sorted_and_once_each(self):
        p = plan(
            [
                link(7, "bl:team:basketball:madeup state", "team"),
                link(7),
                link(7),  # the same tie twice in the file
                link(7, "wikidata:Q230", "place", role="title"),
            ]
        )
        assert p.write == {7: {"batch": TAG, "title": [103], "options": [101, 102]}}
        assert p.summary() == {
            "rows_read": 4,
            "markets_to_write": 1,
            "ties_to_write": 3,
            "links_skipped_by_reason": {},
            "markets_skipped_by_reason": {},
        }

    def test_the_payload_carries_ids_and_the_tag_and_nothing_wide(self):
        payload = plan([link(7)]).write[7]
        assert set(payload) == {"batch", "title", "options"}
        assert all(isinstance(i, int) for i in payload["title"] + payload["options"])

    @pytest.mark.parametrize(
        "row,why",
        [
            ("not a dict", "not an object"),
            (link("7"), "no market id"),
            (link(True), "no market id"),
            (link(0), "no market id"),
            (link(7, ref=""), "no ref"),
            (link(7, ref="x" * 201), "no ref"),
            (link(7, kind="wizard"), "catalog kind"),
            (link(7, role="subtitle"), "role"),
        ],
    )
    def test_a_bad_row_is_skipped_with_its_reason_and_the_rest_still_plans(self, row, why):
        p = plan([row, link(8)], markets={8: OBJECT})
        assert list(p.write) == [8]
        assert p.skipped_links[0]["why"] == lb.SKIP_INVALID and why in p.skipped_links[0]["detail"]

    def test_a_tie_to_an_entity_that_is_not_in_the_registry_is_left_out(self):
        # the loader skipped it (its own name is shared): the market is not tied by guesswork
        p = plan([link(7, "wikidata:Q999"), link(7)])
        assert p.write[7]["options"] == [101]
        assert p.skipped_links == [
            {"why": lb.SKIP_NO_ENTITY, "market_id": 7, "ref": "wikidata:Q999"}
        ]

    def test_a_tie_to_an_entity_of_another_kind_is_left_out_and_said_apart(self):
        p = plan([link(7, "wikidata:Q230", "team")])
        assert p.write == {} and p.skipped_links[0]["why"] == lb.SKIP_KIND

    def test_a_market_that_does_not_exist_is_counted_not_invented(self):
        p = plan([link(7), link(8)], markets={8: OBJECT})
        assert list(p.write) == [8] and p.skipped_links[0] == {
            "why": lb.SKIP_NO_MARKET,
            "market_id": 7,
            "ref": "wikidata:Q1",
        }

    @pytest.mark.parametrize("shape", ["array", "string", "number"])
    def test_a_legacy_shaped_metadata_value_is_never_rewritten(self, shape):
        p = plan([link(7)], markets={7: lb.MarketState(shape)})
        assert p.write == {} and p.skipped_markets == [
            {"why": lb.SKIP_SHAPE, "market_id": 7, "ties": 1}
        ]

    def test_a_market_with_no_metadata_remembers_that_this_run_made_the_object(self):
        assert plan([link(7)], markets={7: NULL}).write[7]["made_the_object"] is True
        assert "made_the_object" not in plan([link(7)], markets={7: OBJECT}).write[7]

    def test_another_batchs_ties_are_never_overwritten(self):
        held = lb.MarketState("object", {"batch": "cu13903:earlier", "title": [], "options": [5]})
        p = plan([link(7)], markets={7: held})
        assert p.write == {} and p.skipped_markets[0]["why"] == lb.SKIP_OTHER_BATCH

    @pytest.mark.parametrize("squatter", ["a string", [1, 2], 7, {"title": [1]}])
    def test_anything_else_under_the_key_is_never_overwritten(self, squatter):
        p = plan([link(7)], markets={7: lb.MarketState("object", squatter)})
        assert p.write == {} and p.skipped_markets[0]["why"] == lb.SKIP_OTHER_BATCH

    def test_the_same_file_again_plans_nothing(self):
        rows = [link(7), link(7, "wikidata:Q230", "place", role="title"), link(8), link(9)]
        first = plan(rows, markets={7: OBJECT, 8: NULL, 9: OBJECT})
        after = {m: lb.MarketState("object", payload) for m, payload in first.write.items()}
        second = plan(rows, markets=after)
        assert second.write == {} and second.skipped_links == []
        assert {s["why"] for s in second.skipped_markets} == {lb.SKIP_SAME} and len(
            second.skipped_markets
        ) == 3

    def test_the_same_batch_with_more_ties_rewrites_and_keeps_what_the_first_run_knew(self):
        held = lb.MarketState(
            "object", {"batch": TAG, "title": [], "options": [101], "made_the_object": True}
        )
        p = plan([link(7), link(7, "bl:team:basketball:madeup state", "team")], markets={7: held})
        assert p.write[7] == {
            "batch": TAG,
            "title": [],
            "options": [101, 102],
            "made_the_object": True,
        }

    def test_a_market_may_not_carry_more_ties_than_the_cap(self, monkeypatch):
        monkeypatch.setattr(lb, "MAX_IDS_PER_MARKET", 2)
        entities = {("person", f"wikidata:Q{i}"): i for i in range(1, 5)}
        kinds = {f"wikidata:Q{i}": {"person"} for i in range(1, 5)}
        p = plan([link(7, f"wikidata:Q{i}") for i in range(1, 5)], entities=entities, kinds=kinds)
        assert p.write == {} and p.skipped_markets == [
            {"why": lb.SKIP_TOO_MANY, "market_id": 7, "ties": 4}
        ]

    def test_one_bad_market_never_wipes_the_others(self):
        rows = [link(m) for m in range(1, 40)]
        markets = {m: OBJECT for m in range(1, 40)}
        markets[13] = lb.MarketState("array")
        del markets[21]
        p = plan(rows, markets=markets)
        assert len(p.write) == 37 and len(p.skipped_markets) == 1 and len(p.skipped_links) == 1


class TestTheWrite:
    PAYLOAD = {"batch": TAG, "title": [103], "options": [101, 102]}

    def test_it_sets_one_key_and_keeps_every_other(self):
        text = sql(lb._write_statement(7, self.PAYLOAD))
        assert text.startswith(
            "UPDATE futures_markets SET market_metadata=(coalesce(futures_markets.market_metadata, "
            "'{}'::jsonb) || %(links_patch)s::JSONB) WHERE futures_markets.id = "
        )
        assert params(lb._write_statement(7, self.PAYLOAD))["links_patch"] == {
            lb.LINKS_KEY: self.PAYLOAD
        }

    def test_updated_at_is_not_touched(self):
        stmt = lb._write_statement(7, self.PAYLOAD)
        assert "updated_at" not in sql(stmt)
        # and the write goes through a table clause with no `onupdate` to fire
        assert [c.name for c in lb._MARKETS.c] == ["id", "market_metadata"]

    def test_the_patch_is_bound_as_json_once(self):
        # `cast(json.dumps(x), JSONB)` double-encodes (tests/test_jsonb_containment_bind.py)
        bind = (
            lb._write_statement(7, self.PAYLOAD)
            .compile(dialect=postgresql.dialect())
            .binds["links_patch"]
        )
        assert isinstance(bind.type, JSONB) and isinstance(bind.value, dict)

    def test_the_where_repeats_the_plans_own_conditions(self):
        text = sql(lb._write_statement(7, self.PAYLOAD))
        assert (
            "(futures_markets.market_metadata IS NULL OR jsonb_typeof(futures_markets.market_metadata) = "
            in text
        )
        assert (
            "((futures_markets.market_metadata -> 'cu_entity_links') IS NULL OR "
            "((futures_markets.market_metadata -> 'cu_entity_links') ->> 'batch') = "
        ) in text
        assert TAG in params(lb._write_statement(7, self.PAYLOAD)).values()

    def test_the_key_is_not_the_enrichments(self):
        # the profile is rewritten on every enrichment pass, with `||` on its own key
        assert lb.LINKS_KEY != DISCOVER_LLM_METADATA_KEY
        enrich = (pathlib.Path(lb.__file__).parents[1] / "tasks" / "enrich_markets.py").read_text(
            encoding="utf-8"
        )
        assert (
            "{DISCOVER_LLM_METADATA_KEY: profile}" in enrich
            and 'base_metadata.op("||")(profile_patch)' in enrich
        )
        assert lb.LINKS_KEY not in enrich


class TestAVenueRefreshKeepsTheTies:
    """Review finding at 0fdd6e9e6c: the Kalshi and Polymarket parent polls build a
    market's metadata fresh and carry back only the listed keys. A key that is not
    on the list is erased by the next refresh, the batch tag with it, so undo would
    no longer find the market and a retry would write it again."""

    PAYLOAD = {"batch": TAG, "title": [103], "options": [101, 102]}

    def test_the_key_is_one_the_polls_carry_back(self):
        from app.utils import futures_liveness as fl

        assert lb.LINKS_KEY is fl.ENTITY_LINKS_METADATA_KEY == "cu_entity_links"
        assert fl.ENTITY_LINKS_METADATA_KEY in fl.CARRIED_METADATA_KEYS

    def test_the_carry_statement_restores_it_from_the_existing_row(self):
        from sqlalchemy import column

        from app.utils.futures_liveness import preserve_venue_settled

        merged = preserve_venue_settled({"fresh": 1}, column("market_metadata", JSONB))
        text = sql(merged)
        assert "jsonb_strip_nulls(jsonb_build_object(" in text and "||" in text
        assert "cu_entity_links" in merged.compile(dialect=postgresql.dialect()).params.values()

    @pytest.mark.parametrize("poll", ["kalshi.py", "polymarket.py"])
    def test_both_parent_polls_write_metadata_through_the_carry(self, poll):
        source = (pathlib.Path(lb.__file__).parents[1] / "tasks" / poll).read_text(encoding="utf-8")
        assert '"market_metadata": preserve_venue_settled(' in source

    @staticmethod
    def refresh(existing, fresh):
        """What `preserve_venue_settled` computes, in plain Python: the fresh dict,
        with the carried keys of the existing row laid back over it."""
        from app.utils.futures_liveness import CARRIED_METADATA_KEYS

        kept = {
            k: existing[k] for k in CARRIED_METADATA_KEYS if (existing or {}).get(k) is not None
        }
        return ({**(fresh or {}), **kept}) or None

    def test_two_polls_later_the_ties_and_the_tag_are_there_and_venue_fields_are_fresh(self):
        market = {
            "shape": {"side_kind": "a"},
            "kalshi_event_ticker": "KXOLD",
            "discover_llm": {"topic": "golf"},
        }
        first = plan(
            [link(7), link(7, "wikidata:Q230", "place", role="title")], markets={7: OBJECT}
        )
        market = {**market, lb.LINKS_KEY: first.write[7]}
        for ticker in ("KXNEW1", "KXNEW2"):  # the poll, twice
            market = self.refresh(market, {"kalshi_event_ticker": ticker, "volume_note": ticker})
            assert market[lb.LINKS_KEY] == {"batch": TAG, "title": [103], "options": [101]}
            assert market["kalshi_event_ticker"] == ticker and market["shape"] == {"side_kind": "a"}
        # the same file and batch again: nothing to write, the market still carries it
        again = plan(
            [link(7), link(7, "wikidata:Q230", "place", role="title")],
            markets={7: lb.MarketState("object", market[lb.LINKS_KEY])},
        )
        assert again.write == {} and again.skipped_markets[0]["why"] == lb.SKIP_SAME
        # and undo still finds it by its tag
        assert market[lb.LINKS_KEY]["batch"] == TAG

    def test_without_the_carry_the_refresh_would_erase_them(self, monkeypatch):
        # the negative control: this is the state the review found
        from app.utils import futures_liveness as fl

        monkeypatch.setattr(
            fl,
            "CARRIED_METADATA_KEYS",
            tuple(k for k in fl.CARRIED_METADATA_KEYS if k != lb.LINKS_KEY),
        )
        market = self.refresh(
            {lb.LINKS_KEY: self.PAYLOAD, "shape": {"x": 1}}, {"kalshi_event_ticker": "KXNEW"}
        )
        assert lb.LINKS_KEY not in market and market["shape"] == {"x": 1}

    def test_a_refresh_of_a_market_that_only_ever_held_the_ties_keeps_them(self):
        made = {"batch": TAG, "title": [], "options": [101], "made_the_object": True}
        assert self.refresh({lb.LINKS_KEY: made}, None) == {lb.LINKS_KEY: made}


class Result:
    def __init__(self, rows=(), scalar=None, rowcount=0):
        self._rows, self._scalar, self.rowcount = list(rows), scalar, rowcount

    def __iter__(self):
        return iter(self._rows)

    def scalar_one(self):
        return self._scalar


class ScriptedSession:
    def __init__(self, script=()):
        self.script, self.statements, self.commits, self.rollbacks = list(script), [], 0, 0

    async def execute(self, stmt, *a, **k):
        self.statements.append(stmt)
        return self.script.pop(0) if self.script else Result()

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    def writes(self):
        return [s for s in self.statements if sql(s).split()[0] in {"INSERT", "UPDATE", "DELETE"}]


def write_links(tmp_path, rows, name="links.jsonl.gz"):
    path = tmp_path / name
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in rows) + "\n")
    return str(path)


def snapshot(markets):
    """The three reads `_snapshot` makes: entities by ref, promoted rows, market states."""
    return [
        Result(
            rows=[(101, "person", "wikidata:Q1"), (102, "team", "bl:team:basketball:madeup state")]
        ),
        Result(
            rows=[(104, "creative_work", ["bl:creative_work:film:hoppers", 7])]
        ),  # a promoted row
        Result(rows=markets),
    ]


class TestBackfill:
    ROWS = [
        link(7),
        link(7, "bl:team:basketball:madeup state", "team", role="title"),
        link(8),
        link(9, "bl:creative_work:film:hoppers", "creative_work"),
        link(9, "wikidata:Q404"),
        link(10),
    ]
    MARKETS = [(7, "object", None), (8, None, None), (9, "object", None), (10, "array", None)]

    async def test_dry_run_is_the_default_and_writes_nothing(self, tmp_path):
        session = ScriptedSession(snapshot(self.MARKETS))
        out = await lb.backfill_entity_links(session, write_links(tmp_path, self.ROWS), batch="b1")
        assert out["dry_run"] is True and out["batch"] == TAG
        assert session.writes() == [] and session.commits == 0
        assert (out["rows_read"], out["markets_to_write"], out["ties_to_write"]) == (6, 3, 4)
        assert out["links_skipped_by_reason"] == {lb.SKIP_NO_ENTITY: 1}
        assert out["markets_skipped_by_reason"] == {lb.SKIP_SHAPE: 1}
        assert out["markets_written"] == 0

    async def test_an_entity_promoted_since_it_was_loaded_is_found_by_its_old_ref(self, tmp_path):
        session = ScriptedSession(snapshot(self.MARKETS))
        out = await lb.backfill_entity_links(session, write_links(tmp_path, self.ROWS), batch="b1")
        assert lb.SKIP_NO_ENTITY not in {
            s["why"] for s in out["skipped_links_sample"] if s.get("ref", "").startswith("bl:")
        }
        assert "entity_metadata ? " in sql(session.statements[1])

    async def test_the_snapshot_asks_only_for_the_files_own_refs_and_markets(self, tmp_path):
        session = ScriptedSession(snapshot(self.MARKETS))
        await lb.backfill_entity_links(session, write_links(tmp_path, self.ROWS), batch="b1")
        asked = [
            next(v for v in params(s).values() if isinstance(v, list))
            for s in (session.statements[0], session.statements[2])
        ]
        assert asked == [
            [
                "bl:creative_work:film:hoppers",
                "bl:team:basketball:madeup state",
                "wikidata:Q1",
                "wikidata:Q404",
            ],
            [7, 8, 9, 10],
        ]
        assert len(session.statements) == 3

    async def test_a_real_run_writes_one_statement_a_market_and_reports_it(self, tmp_path):
        session = ScriptedSession(
            snapshot(self.MARKETS) + [Result(rowcount=1), Result(rowcount=1), Result(rowcount=0)]
        )
        out = await lb.backfill_entity_links(
            session, write_links(tmp_path, self.ROWS), batch="b1", dry_run=False
        )
        writes = session.writes()
        assert len(writes) == 3 and all(
            sql(w).startswith("UPDATE futures_markets SET market_metadata=") for w in writes
        )
        patches = [params(w)["links_patch"][lb.LINKS_KEY] for w in writes]
        assert patches == [
            {"batch": TAG, "title": [102], "options": [101]},
            {"batch": TAG, "title": [], "options": [101], "made_the_object": True},
            {"batch": TAG, "title": [], "options": [104]},
        ]
        # the third market changed between the snapshot and the write: counted, not forced
        assert (out["markets_written"], out["markets_changed_since_the_plan"]) == (2, 1)
        assert session.commits == 1

    async def test_a_second_run_over_what_the_first_wrote_writes_nothing(self, tmp_path):
        after = [
            (7, "object", {"batch": TAG, "title": [102], "options": [101]}),
            (8, "object", {"batch": TAG, "title": [], "options": [101], "made_the_object": True}),
            (9, "object", {"batch": TAG, "title": [], "options": [104]}),
            (10, "array", None),
        ]
        session = ScriptedSession(snapshot(after))
        out = await lb.backfill_entity_links(
            session, write_links(tmp_path, self.ROWS), batch="b1", dry_run=False
        )
        assert session.writes() == [] and out["markets_to_write"] == 0
        assert out["markets_skipped_by_reason"] == {lb.SKIP_SAME: 3, lb.SKIP_SHAPE: 1}

    async def test_a_bad_batch_is_refused_before_the_file_is_opened(self, tmp_path):
        with pytest.raises(ValueError):
            await lb.backfill_entity_links(
                ScriptedSession(), str(tmp_path / "missing.jsonl"), batch="Not OK"
            )


class TestUndo:
    async def test_dry_run_is_the_default_and_only_counts(self):
        session = ScriptedSession([Result(scalar=12)])
        out = await lb.remove_link_backfill(session, batch="b1")
        assert out == {"batch": TAG, "dry_run": True, "markets_carrying_the_batch": 12}
        assert session.writes() == [] and session.commits == 0
        assert "((futures_markets.market_metadata -> 'cu_entity_links') ->> 'batch') = " in sql(
            session.statements[0]
        )

    async def test_a_real_undo_drops_the_key_only_from_the_batchs_own_markets(self):
        session = ScriptedSession([Result(scalar=12), Result(rowcount=12)])
        out = await lb.remove_link_backfill(session, batch="b1", dry_run=False)
        assert out["markets_restored"] == 12 and session.commits == 1
        (undo,) = session.writes()
        text = sql(undo)
        assert text.startswith("UPDATE futures_markets SET market_metadata=CASE WHEN ")
        assert "futures_markets.market_metadata - 'cu_entity_links'" in text
        assert (
            "END WHERE ((futures_markets.market_metadata -> 'cu_entity_links') ->> 'batch') = "
            in text
        )
        assert TAG in params(undo).values() and "updated_at" not in text

    async def test_null_goes_back_only_where_this_batch_made_the_object_and_nothing_was_added(self):
        session = ScriptedSession([Result(scalar=1), Result(rowcount=1)])
        await lb.remove_link_backfill(session, batch="b1", dry_run=False)
        text = sql(session.writes()[0])
        assert "->> 'made_the_object') = " in text
        assert (
            "(futures_markets.market_metadata - 'cu_entity_links') = '{}'::jsonb) THEN NULL ELSE"
            in text
        )

    async def test_a_batch_that_wrote_nothing_undoes_nothing(self):
        session = ScriptedSession([Result(scalar=0)])
        out = await lb.remove_link_backfill(session, batch="never-run", dry_run=False)
        assert session.writes() == [] and "markets_restored" not in out


class TestWhatItNeverDoes:
    SOURCE = pathlib.Path(lb.__file__).read_text(encoding="utf-8")

    def test_no_model_is_called(self):
        for word in ("llm_client", "openai", "anthropic", "LLMCall", "chat.completions"):
            assert word not in self.SOURCE, word

    def test_it_is_not_scheduled_and_no_route_exposes_it(self):
        import app

        root = pathlib.Path(app.__file__).parent
        for path in [root / "tasks" / "__init__.py", *sorted((root / "routes").glob("*.py"))]:
            text = path.read_text(encoding="utf-8")
            assert (
                "backfill_entity_links" not in text and "entity_link_backfill" not in text
            ), path.name

    def test_every_writer_defaults_to_a_dry_run(self):
        import inspect

        for fn in (
            lb.backfill_entity_links,
            lb.remove_link_backfill,
            entity_seed.backfill_entity_links_impl,
        ):
            assert inspect.signature(fn).parameters["dry_run"].default is True, fn.__name__

    def test_the_tag_is_the_catalogs(self):
        from app.services.entity_registry import catalog_tag

        assert catalog_tag("b1") == TAG


class TestTheTask:
    async def test_it_is_a_dry_run_unless_told_otherwise_and_records_its_result(self, monkeypatch):
        seen, markers = {}, []

        @asynccontextmanager
        async def _session(**kwargs):
            yield ScriptedSession()

        async def _backfill(session, path, *, batch, dry_run=True):
            seen.update(path=path, batch=batch, dry_run=dry_run)
            return {"dry_run": dry_run, "markets_to_write": 3}

        async def _marker(session, ref, payload):
            markers.append((ref, payload["ok"]))

        monkeypatch.setattr(entity_seed, "get_task_session", _session)
        monkeypatch.setattr(entity_seed, "_write_seed_marker", _marker)
        monkeypatch.setattr(lb, "backfill_entity_links", _backfill)
        out = await entity_seed.backfill_entity_links_impl(
            "entities/cu13903_links_wave1.jsonl.gz", "b1"
        )
        assert seen["dry_run"] is True and seen["path"].endswith(
            "/data/entities/cu13903_links_wave1.jsonl.gz"
        )
        assert out["ok"] is True and markers == [("seed_diag:entity_links", True)]
        markers.clear()
        await entity_seed.backfill_entity_links_impl(
            "entities/cu13903_links_wave1.jsonl.gz", "b1", write_marker=False
        )
        assert markers == []

    async def test_a_failure_is_rolled_back_recorded_and_raised(self, monkeypatch):
        session, markers = ScriptedSession(), []

        @asynccontextmanager
        async def _session(**kwargs):
            yield session

        async def _backfill(s, path, *, batch, dry_run=True):
            raise RuntimeError("the file is not there")

        async def _marker(s, ref, payload):
            markers.append((ref, payload["ok"], "the file is not there" in payload["error"]))

        monkeypatch.setattr(entity_seed, "get_task_session", _session)
        monkeypatch.setattr(entity_seed, "_write_seed_marker", _marker)
        monkeypatch.setattr(lb, "backfill_entity_links", _backfill)
        with pytest.raises(RuntimeError):
            await entity_seed.backfill_entity_links_impl("entities/links.jsonl.gz", "b1")
        assert session.rollbacks == 1 and markers == [("seed_diag:entity_links", False, True)]

    def test_the_file_must_sit_under_backend_data(self):
        for bad in ["../app/config.py", "/etc/passwd", "entities/../../.env"]:
            with pytest.raises(ValueError):
                entity_seed.catalog_path(bad)

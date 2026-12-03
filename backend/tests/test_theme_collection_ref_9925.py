"""#9925 — a Discover theme card's `collection_ref`: the producer and its gates.

SHIP: tap "View collection" on a genuinely eligible Discover theme and open its
complete, automatically maintained page. Pillars DISCOVER / MATCHING / TRUTH.

The target is chosen by ``resolve_collection_target`` (contract §5 steps 0–3)
and only then checked (step 4). Every refusal arm below has a sibling that
emits, so a test cannot pass by refusing everything.
"""

from __future__ import annotations

import ast
import asyncio
import copy
import inspect
import textwrap
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from app.utils import theme_collection_ref as tcr
from app.utils import theme_definitions as td
from app.utils.feed_cache import feed_response_cache_key

AI_IDS = [61461524, 13791997, 5550001]
OSCAR_IDS = [6173044, 6173045]
AI_CID, OSCARS_CID, IPOS_CID = 10, 9, 11


# ---------------------------------------------------------------------------
# Doubles
# ---------------------------------------------------------------------------


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return list(self._rows)


class _Session:
    """Answers the two statements this module issues, by their SQL, and
    records every statement and how the session was released.

    ``delay``/``error`` act on the statement; ``rollback_delay``/
    ``rollback_error`` on the release after a failed or timed-out read."""

    def __init__(self, *, published=(), edges=(), error=None, delay=0.0,
                 rollback_delay=0.0, rollback_error=None):
        self.published = list(published)
        self.edges = list(edges)
        self.error = error
        self.delay = delay
        self.rollback_delay = rollback_delay
        self.rollback_error = rollback_error
        self.statements = []
        self.in_savepoint = []
        self.rollbacks = 0
        self.released = []  # "rollback" / "close" / "invalidate", in order
        self.cancelled_ops = []  # "execute" / "rollback" / "invalidate" when cancelled
        self._nested = False

    @asynccontextmanager
    async def begin_nested(self):
        self._nested = True
        try:
            yield
        finally:
            self._nested = False

    async def execute(self, statement, params=None):
        self.statements.append((str(statement), params))
        self.in_savepoint.append(self._nested)
        if self.delay:
            try:
                await asyncio.sleep(self.delay)
            except asyncio.CancelledError:
                self.cancelled_ops.append("execute")
                raise
        if self.error:
            raise self.error
        sql = str(statement)
        if "FROM event_edges" in sql:
            ids = set(params["ids"])
            return _Rows([r for r in self.edges if r[5] in ids])
        return _Rows(self.published)

    async def rollback(self):
        self.rollbacks += 1
        self.released.append("rollback")
        if self.rollback_delay:
            try:
                await asyncio.sleep(self.rollback_delay)
            except asyncio.CancelledError:
                self.cancelled_ops.append("rollback")
                raise
        if self.rollback_error:
            raise self.rollback_error

    async def close(self):
        self.released.append("close")

    async def invalidate(self):
        self.released.append("invalidate")


def factory(session):
    """A session factory that hands out ``session`` and counts the hand-outs."""
    def make():
        make.calls += 1
        return session
    make.calls = 0
    return make


async def _drain_abandoned():
    """Let every read the caller stopped waiting for finish its cleanup. The
    set empties from each task's done callback, which needs a loop turn (an
    await on already-finished tasks does not yield)."""
    while tcr._abandoned_reads:
        await asyncio.gather(*list(tcr._abandoned_reads), return_exceptions=True)
        await asyncio.sleep(0)


def edge(cid, slug, child, *, pub="published", rev=18, name=None):
    return (cid, slug, name or {"ai": "AI", "oscars-2027": "Oscars 2027"}.get(slug, slug),
            pub, rev, child)


def snapshot(cid, slug, rev, shown, *, folded=(), withheld=None, complete=True):
    return {
        "container_id": cid, "slug": slug, "name": "x", "revision": rev,
        "inventory_complete": complete, "shown_ids": list(shown),
        "folded_ids": list(folded), "withheld": withheld or {"row_missing": []},
        "shown_count": len(shown), "eligible_count": len(shown) + len(folded),
    }


class _Snapshots:
    def __init__(self, store):
        self.store = store
        self.calls = []

    async def __call__(self, cid, rev):
        self.calls.append((cid, rev))
        return copy.deepcopy(self.store.get((cid, rev)))


def story_bundle(story_key, ids, *, bundle_id=None):
    return {
        "type": "bundle",
        "score": 50,
        "data": {
            "id": bundle_id or f"theme:{story_key}:{'-'.join(map(str, ids))}",
            "title": "AI", "kind": "theme", "story_key": story_key,
            "shared_question": "What happens next in AI?",
            "item_count": len(ids), "member_ids": list(ids),
            "items": [{"type": "futures", "data": {"id": i}} for i in ids],
            "debug_bundles": {"grouped_by": "story_key", "member_ids": list(ids)},
        },
    }


def awards_bundle(group_id, ids):
    return {
        "type": "bundle",
        "score": 40,
        "data": {
            "id": f"theme:{group_id}:{'-'.join(map(str, ids))}",
            "title": "Best Picture", "kind": "theme", "group_id": group_id,
            "shared_question": "Oscars 2027: Best Picture Winner",
            "item_count": len(ids), "member_ids": list(ids),
            "items": [{"type": "futures", "data": {"id": i}} for i in ids],
            "debug_bundles": {"grouped_by": "group_id", "member_ids": list(ids)},
        },
    }


def published(*pairs):
    slugs = {AI_CID: "ai", OSCARS_CID: "oscars-2027", IPOS_CID: "ipos"}
    return tcr.PublishedThemes(tuple(tcr.PublishedTheme(c, slugs[c], r) for c, r in pairs))


AI_EDGES = [edge(AI_CID, "ai", i) for i in AI_IDS]
OSCAR_EDGES = [edge(OSCARS_CID, "oscars-2027", i, rev=7) for i in OSCAR_IDS]
SNAPS = {
    (AI_CID, 18): snapshot(AI_CID, "ai", 18, [*AI_IDS, 777, 778]),
    (OSCARS_CID, 7): snapshot(OSCARS_CID, "oscars-2027", 7, [*OSCAR_IDS, 999]),
}


async def _attach(items, *, edges, pub, snaps=SNAPS, **kw):
    db = _Session(edges=edges)
    reader = _Snapshots(snaps)
    reports = []
    out = await tcr.attach_theme_collection_refs(
        items, published=pub, read_snapshot=reader, observe=reports.append,
        session_factory=factory(db), **kw
    )
    return out, (reports[0] if reports else None), db, reader


def ref_of(item):
    return item["data"].get("collection_ref")


def reason_of(item):
    return item["data"]["debug_bundles"][tcr.DEBUG_KEY]


# ---------------------------------------------------------------------------
# Eligible: AI (mapped story key) and Oscars (awards group, no map entry)
# ---------------------------------------------------------------------------


async def test_an_eligible_ai_theme_links_to_the_canonical_page_with_the_full_count():
    bundle = story_bundle("story:ai", AI_IDS)
    out, report, _, _ = await _attach(
        [bundle], edges=AI_EDGES, pub=published((AI_CID, 18))
    )
    assert ref_of(out[0]) == {
        "slug": "ai", "name": "AI", "revision": 18,
        # the page's shown_count, never the card's preview count
        "collection_count": 5,
    }
    assert out[0]["data"]["item_count"] == 3  # preview count is untouched
    assert out[0]["data"]["items"] == bundle["data"]["items"]
    assert report == {bundle["data"]["id"]: tcr.EMITTED}


async def test_an_eligible_awards_theme_links_to_its_edition():
    bundle = awards_bundle("polymarket:42", OSCAR_IDS)
    out, _, _, _ = await _attach(
        [bundle], edges=OSCAR_EDGES, pub=published((OSCARS_CID, 7))
    )
    assert ref_of(out[0]) == {
        "slug": "oscars-2027", "name": "Oscars 2027", "revision": 7, "collection_count": 3,
    }


async def test_the_name_is_the_containers_name_never_the_bundle_header():
    bundle = awards_bundle("polymarket:42", OSCAR_IDS)
    assert bundle["data"]["title"] == "Best Picture"
    out, _, _, _ = await _attach(
        [bundle], edges=OSCAR_EDGES, pub=published((OSCARS_CID, 7))
    )
    assert ref_of(out[0])["name"] == "Oscars 2027"


async def test_a_preview_member_the_page_folded_still_links():
    """R-5: shown ∪ folded — one question with two venues is not a refusal."""
    snaps = {(AI_CID, 18): snapshot(AI_CID, "ai", 18, AI_IDS[:2], folded=[AI_IDS[2]])}
    out, _, _, _ = await _attach(
        [story_bundle("story:ai", AI_IDS)], edges=AI_EDGES, pub=published((AI_CID, 18)),
        snaps=snaps,
    )
    assert ref_of(out[0])["collection_count"] == 2


# ---------------------------------------------------------------------------
# Steps 0–3: the target is determined, never searched for
# ---------------------------------------------------------------------------


async def test_a_mapped_key_whose_target_does_not_admit_the_preview_never_falls_back():
    """story:ai over Oscars members: oscars-2027 admits them and is published,
    but the map names ai, so there is no ref — never oscars-2027."""
    out, _, _, reader = await _attach(
        [story_bundle("story:ai", OSCAR_IDS)], edges=OSCAR_EDGES,
        pub=published((OSCARS_CID, 7)),
    )
    assert ref_of(out[0]) is None
    assert reason_of(out[0]) == td.MAPPED_TARGET_ABSENT
    assert reader.calls == []  # no step-4 read for a target that was never chosen


async def test_the_page_wins_when_a_mapped_card_contains_an_unadmitted_market():
    ids = [*AI_IDS, 4242]  # 4242 has no ai edge
    out, _, _, _ = await _attach(
        [story_bundle("story:ai", ids)], edges=AI_EDGES, pub=published((AI_CID, 18))
    )
    assert ref_of(out[0])["slug"] == "ai"
    assert out[0]["data"]["member_ids"] == AI_IDS
    assert out[0]["data"]["item_count"] == len(AI_IDS)
    assert out[1] == {"type": "futures", "data": {"id": 4242}}


async def test_an_unmapped_key_admitted_by_two_containers_is_ambiguous():
    edges = [*AI_EDGES, *(edge(IPOS_CID, "ipos", i, rev=3) for i in AI_IDS)]
    out, _, _, _ = await _attach(
        [story_bundle("story:ipo_markets", AI_IDS)], edges=edges,
        pub=published((AI_CID, 18), (IPOS_CID, 3)),
    )
    assert ref_of(out[0]) is None
    assert reason_of(out[0]) == td.NO_MAP_ENTRY_AMBIGUOUS


async def test_a_prior_edition_awards_group_has_no_link():
    """KXOSCAR-26 members hold no theme_rule edge into oscars-2027."""
    last_year = [5100001, 5100002]
    out, _, _, _ = await _attach(
        [awards_bundle("polymarket:26", last_year)], edges=OSCAR_EDGES,
        pub=published((OSCARS_CID, 7)),
    )
    assert ref_of(out[0]) is None
    assert reason_of(out[0]) == td.PREVIEW_SPANS_COLLECTIONS


async def test_a_mixed_awards_group_has_no_link():
    out, _, _, _ = await _attach(
        [awards_bundle("polymarket:77", [OSCAR_IDS[0], 8800001])], edges=OSCAR_EDGES,
        pub=published((OSCARS_CID, 7)),
    )
    assert ref_of(out[0]) is None


async def test_swings_is_never_a_collection_even_when_every_member_is_ai():
    out, _, _, _ = await _attach(
        [story_bundle("swings", AI_IDS)], edges=AI_EDGES, pub=published((AI_CID, 18))
    )
    assert ref_of(out[0]) is None
    assert reason_of(out[0]) == td.SWINGS_NOT_A_COLLECTION


async def test_a_mapped_target_that_is_unpublished_never_redirects():
    """ipos unpublished, ai published, both admit the pack: no ref, never ai."""
    fmap = {"story:ipo_markets": "ipos"}
    reg = {**td.REGISTRY, "ipos": td.AI.__class__(**{**td.AI.__dict__, "subject": "ipos",
                                                        "feed_keys": ()})}
    edges = [*AI_EDGES, *(edge(IPOS_CID, "ipos", i, pub="unpublished", rev=3) for i in AI_IDS)]
    candidates = tcr.candidates_for(tcr.CandidateRow(*e) for e in edges)
    target, reason = td.resolve_collection_target(
        "story:ipo_markets", AI_IDS, [c for c, _ in candidates.values()],
        registry=reg, feed_key_map=fmap,
    )
    assert target.slug == "ipos" and reason is None
    # …and step 4 then removes it; it does not choose ai.
    out, _, _, _ = await _attach(
        [story_bundle("story:ipo_markets", AI_IDS)], edges=edges, pub=published((AI_CID, 18)),
    )
    assert ref_of(out[0]) is None


# ---------------------------------------------------------------------------
# Step 4 on the target only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["unpublished", "withdrawn"])
async def test_an_unpublished_or_withdrawn_target_has_no_link(state):
    edges = [edge(AI_CID, "ai", i, pub=state) for i in AI_IDS]
    out, _, _, reader = await _attach(
        [story_bundle("story:ai", AI_IDS)], edges=edges, pub=published((OSCARS_CID, 7))
    )
    assert ref_of(out[0]) is None
    assert reason_of(out[0]) == tcr.TARGET_UNPUBLISHED
    assert reader.calls == []


async def test_a_target_without_a_registry_definition_has_no_link():
    """`oscars-2031` parses as a theme slug, but no definition assembles it, so
    nothing keeps that page complete."""
    edges = [edge(12, "oscars-2031", i, rev=1) for i in OSCAR_IDS]
    out, _, _, reader = await _attach(
        [awards_bundle("polymarket:42", OSCAR_IDS)], edges=edges,
        pub=published((OSCARS_CID, 7)),
    )
    assert ref_of(out[0]) is None
    assert reason_of(out[0]) == tcr.TARGET_NOT_MAINTAINED
    assert reader.calls == []


async def test_a_non_theme_container_is_never_a_target():
    edges = [edge(IPOS_CID, "ipos", i, rev=3) for i in AI_IDS]
    out, _, _, _ = await _attach(
        [story_bundle("story:unmapped", AI_IDS)], edges=edges, pub=published((AI_CID, 18)),
    )
    assert ref_of(out[0]) is None
    assert reason_of(out[0]) == td.TARGET_SLUG_NOT_THEME


async def test_a_revision_the_page_is_not_cached_under_has_no_link():
    """The published read (the cache key) says 17; the build reads 18."""
    out, _, _, reader = await _attach(
        [story_bundle("story:ai", AI_IDS)], edges=AI_EDGES, pub=published((AI_CID, 17))
    )
    assert ref_of(out[0]) is None
    assert reason_of(out[0]) == tcr.TARGET_REVISION_MOVED
    assert reader.calls == []


async def test_no_snapshot_at_the_live_revision_is_building_so_no_link():
    out, _, _, reader = await _attach(
        [story_bundle("story:ai", AI_IDS)], edges=AI_EDGES, pub=published((AI_CID, 18)),
        snaps={(AI_CID, 17): SNAPS[(AI_CID, 18)]},
    )
    assert ref_of(out[0]) is None
    assert reason_of(out[0]) == tcr.SNAPSHOT_STALE
    assert reader.calls == [(AI_CID, 18)]


async def test_a_partial_inventory_has_no_link():
    snaps = {(AI_CID, 18): snapshot(AI_CID, "ai", 18, AI_IDS, complete=False)}
    out, _, _, _ = await _attach(
        [story_bundle("story:ai", AI_IDS)], edges=AI_EDGES, pub=published((AI_CID, 18)),
        snaps=snaps,
    )
    assert reason_of(out[0]) == tcr.SNAPSHOT_PARTIAL and ref_of(out[0]) is None


async def test_a_withheld_member_leaves_the_card_and_the_remaining_card_links():
    snaps = {(AI_CID, 18): snapshot(AI_CID, "ai", 18, AI_IDS[:2],
                                    withheld={"low_quality": [AI_IDS[2]]})}
    out, _, _, _ = await _attach(
        [story_bundle("story:ai", AI_IDS)], edges=AI_EDGES, pub=published((AI_CID, 18)),
        snaps=snaps,
    )
    assert ref_of(out[0])["slug"] == "ai"
    assert out[0]["data"]["member_ids"] == AI_IDS[:2]
    assert out[1]["data"]["id"] == AI_IDS[2]


async def test_a_member_absent_from_the_page_leaves_the_card():
    snaps = {(AI_CID, 18): snapshot(AI_CID, "ai", 18, AI_IDS[:2])}
    out, _, _, _ = await _attach(
        [story_bundle("story:ai", AI_IDS)], edges=AI_EDGES, pub=published((AI_CID, 18)),
        snaps=snaps,
    )
    assert ref_of(out[0])["slug"] == "ai"
    assert out[0]["data"]["member_ids"] == AI_IDS[:2]
    assert out[1]["data"]["id"] == AI_IDS[2]


@pytest.mark.parametrize("shown", [[], AI_IDS[:1]])
async def test_fewer_than_two_page_members_compete_as_singles(shown):
    bundle = story_bundle("story:ai", AI_IDS)
    before = copy.deepcopy(bundle)
    snaps = {(AI_CID, 18): snapshot(AI_CID, "ai", 18, shown)}
    out, report, _, _ = await _attach(
        [bundle],
        edges=AI_EDGES,
        pub=published((AI_CID, 18)),
        snaps=snaps,
    )
    assert out == bundle["data"]["items"]
    assert report[bundle["data"]["id"]] == tcr.PAGE_MEMBERSHIP_TOO_SMALL
    assert bundle == before


async def test_a_projected_card_is_scored_by_its_remaining_members_and_never_mutates_the_cache():
    bundle = story_bundle("story:ai", [*AI_IDS, 62178321])
    for member, score in zip(bundle["data"]["items"], [40, 30, 20, 99]):
        member["score"] = score
    bundle["score"] = bundle["_rank_score"] = 99
    before = copy.deepcopy(bundle)
    out, _, _, _ = await _attach(
        [bundle],
        edges=AI_EDGES,
        pub=published((AI_CID, 18)),
    )
    assert out[0]["score"] == out[0]["_rank_score"] == 40
    assert out[1]["score"] == 99
    assert out[0]["data"]["debug_bundles"]["member_ids"] == AI_IDS
    assert bundle == before


async def test_an_oscars_card_uses_only_its_edition_pages_members():
    bundle = awards_bundle("polymarket:42", [*OSCAR_IDS, 5100001])
    out, _, _, _ = await _attach(
        [bundle],
        edges=OSCAR_EDGES,
        pub=published((OSCARS_CID, 7)),
    )
    assert ref_of(out[0])["slug"] == "oscars-2027"
    assert out[0]["data"]["member_ids"] == OSCAR_IDS
    assert out[0]["data"]["item_count"] == 2
    assert out[1]["data"]["id"] == 5100001


@pytest.mark.parametrize("ids,links", [(AI_IDS, True), ([*AI_IDS, 62178321], False)])
async def test_search_keeps_its_whole_family_and_links_only_when_every_member_belongs(
    ids, links
):
    families = [{"family_key": "story:ai", "markets": [{"id": mid} for mid in ids]}]
    before = copy.deepcopy(families)
    out = await tcr.attach_search_family_collection_refs(
        families,
        published=published((AI_CID, 18)),
        read_snapshot=_Snapshots(SNAPS),
        session_factory=factory(_Session(edges=AI_EDGES)),
    )
    assert out[0]["markets"] == before[0]["markets"]
    assert (out[0].get("collection_ref") is not None) is links
    assert families == before


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.update(slug="oscars-2027"),
        lambda s: s.update(folded_ids=["x"]),
        lambda s: s.update(folded_ids=None),
    ],
)
async def test_a_snapshot_that_does_not_describe_this_page_has_no_link(mutate):
    snap = snapshot(AI_CID, "ai", 18, AI_IDS)
    mutate(snap)
    out, _, _, _ = await _attach(
        [story_bundle("story:ai", AI_IDS)], edges=AI_EDGES, pub=published((AI_CID, 18)),
        snaps={(AI_CID, 18): snap},
    )
    assert reason_of(out[0]) == tcr.SNAPSHOT_STALE and ref_of(out[0]) is None


@pytest.mark.parametrize("ids", [[], [61461524, None], [61461524, "13791997"], [True]])
async def test_a_preview_without_integer_ids_has_no_link(ids):
    out, _, db, _ = await _attach(
        [story_bundle("story:ai", ids)], edges=AI_EDGES, pub=published((AI_CID, 18))
    )
    assert ref_of(out[0]) is None
    assert reason_of(out[0]) == tcr.PREVIEW_ID_INVALID


# ---------------------------------------------------------------------------
# Bounded, fail-closed, never mutating
# ---------------------------------------------------------------------------


async def test_nothing_published_means_no_read_and_the_same_list():
    items = [story_bundle("story:ai", AI_IDS)]
    for pub in (None, tcr.PublishedThemes()):
        out, report, db, reader = await _attach(items, edges=AI_EDGES, pub=pub)
        assert out is items and report is None
        assert db.statements == [] and reader.calls == []


async def test_a_deck_without_theme_bundles_or_budget_performs_no_read():
    plain = [{"type": "futures", "data": {"id": 1}},
             {"type": "bundle", "data": {"kind": "comparison", "member_ids": AI_IDS}}]
    out, _, db, _ = await _attach(plain, edges=AI_EDGES, pub=published((AI_CID, 18)))
    assert out is plain and db.statements == []
    items = [story_bundle("story:ai", AI_IDS)]
    out, _, db, _ = await _attach(
        items, edges=AI_EDGES, pub=published((AI_CID, 18)), budget_seconds=0
    )
    assert out is items and db.statements == []


async def test_one_statement_keyed_by_the_page_preview_ids_and_one_snapshot_per_target():
    items = [
        {"type": "futures", "data": {"id": 31337}},
        story_bundle("story:ai", AI_IDS, bundle_id="a"),
        story_bundle("story:ai", AI_IDS[:2], bundle_id="b"),
        awards_bundle("polymarket:42", OSCAR_IDS),
    ]
    out, report, db, reader = await _attach(
        items, edges=[*AI_EDGES, *OSCAR_EDGES],
        pub=published((AI_CID, 18), (OSCARS_CID, 7)),
    )
    (sql, params), = db.statements
    assert "FROM event_edges" in sql and "child_id = ANY(:ids)" in sql
    assert params == {"ids": sorted({*AI_IDS, *OSCAR_IDS}), "source": "theme_rule"}
    assert "31337" not in str(params)  # a non-bundle card is never read
    assert sorted(reader.calls) == [(OSCARS_CID, 7), (AI_CID, 18)]
    assert set(report.values()) == {tcr.EMITTED}
    assert out[0] is items[0]


async def test_the_input_deck_is_never_mutated():
    items = [story_bundle("story:ai", AI_IDS)]
    before = copy.deepcopy(items)
    out, _, _, _ = await _attach(items, edges=AI_EDGES, pub=published((AI_CID, 18)))
    assert ref_of(out[0]) is not None
    assert items == before and "collection_ref" not in items[0]["data"]


async def test_a_stale_ref_on_an_input_bundle_is_removed_when_not_reconfirmed():
    item = story_bundle("story:ai", AI_IDS)
    item["data"]["collection_ref"] = {"slug": "ai", "revision": 3}
    out, _, _, _ = await _attach(
        [item], edges=[edge(AI_CID, "ai", i, pub="withdrawn") for i in AI_IDS],
        pub=published((OSCARS_CID, 7)),
    )
    assert "collection_ref" not in out[0]["data"]


@pytest.mark.parametrize("failure", ["error", "timeout"])
async def test_a_failed_or_slow_read_keeps_every_card_without_a_link(failure):
    db = (
        _Session(edges=AI_EDGES, error=RuntimeError("boom")) if failure == "error"
        else _Session(edges=AI_EDGES, delay=1.0)
    )
    items = [story_bundle("story:ai", AI_IDS)]
    out = await tcr.attach_theme_collection_refs(
        items, published=published((AI_CID, 18)), budget_seconds=0.05,
        read_snapshot=_Snapshots(SNAPS), session_factory=factory(db),
    )
    assert ref_of(out[0]) is None and reason_of(out[0]) == tcr.READ_FAILED
    assert out[0]["data"]["items"] == items[0]["data"]["items"]
    await _drain_abandoned()
    # The read's own session is rolled back and closed, never left open.
    assert db.released == ["rollback", "close"]


async def test_a_successful_read_closes_its_own_session_without_a_rollback():
    out, report, db, _ = await _attach(
        [story_bundle("story:ai", AI_IDS)], edges=AI_EDGES, pub=published((AI_CID, 18))
    )
    assert set(report.values()) == {tcr.EMITTED}
    assert db.released == ["close"]


# ---------------------------------------------------------------------------
# The review's two bounds (#9925 independent review, P1 ×2): a stalled read or a
# stalled/failing cleanup never holds the request past its budget, never
# escapes, and never touches the request's session.
# ---------------------------------------------------------------------------


@pytest.fixture
def short_cleanup(monkeypatch):
    monkeypatch.setattr(tcr, "THEME_REF_CLEANUP_STEP_SECONDS", 0.05)


async def _timed(coro):
    loop = asyncio.get_running_loop()
    started = loop.time()
    value = await coro
    return value, loop.time() - started


def test_cleanup_step_timeout_constant_is_at_most_one_second():
    assert tcr.THEME_REF_CLEANUP_STEP_SECONDS <= 1.0


async def test_a_slow_rollback_after_a_timeout_does_not_extend_the_wait(short_cleanup):
    # The statement outlives the 50 ms budget, and its rollback would take 30 s:
    # the caller returns early without waiting out `delay`, and the read's own
    # cleanup cancels the stalled rollback at its step bound and invalidates
    # the connection instead (#13934: widen slack far below 30s to survive slow CI runners).
    db = _Session(edges=AI_EDGES, delay=30.0, rollback_delay=30.0)
    items = [story_bundle("story:ai", AI_IDS)]
    out, elapsed = await _timed(tcr.attach_theme_collection_refs(
        items, published=published((AI_CID, 18)), budget_seconds=0.05,
        read_snapshot=_Snapshots(SNAPS), session_factory=factory(db),
    ))
    assert elapsed < 10.0, elapsed
    assert reason_of(out[0]) == tcr.READ_FAILED and ref_of(out[0]) is None
    tail, tail_elapsed = await _timed(_drain_abandoned())
    assert tail_elapsed < 10.0, tail_elapsed
    assert db.released == ["rollback", "invalidate"]
    assert db.cancelled_ops == ["execute", "rollback"]


async def test_a_rollback_error_never_escapes_into_the_feed(short_cleanup):
    db = _Session(
        edges=AI_EDGES, error=RuntimeError("statement failed"),
        rollback_error=RuntimeError("connection is closed"),
    )
    items = [story_bundle("story:ai", AI_IDS), {"type": "event", "data": {"id": 7}}]
    out = await tcr.attach_theme_collection_refs(
        items, published=published((AI_CID, 18)), budget_seconds=0.25,
        read_snapshot=_Snapshots(SNAPS), session_factory=factory(db),
    )
    assert reason_of(out[0]) == tcr.READ_FAILED and ref_of(out[0]) is None
    assert out[1] is items[1]
    assert db.released == ["rollback", "invalidate"]


async def test_cleanup_that_cannot_even_invalidate_is_abandoned_not_raised(short_cleanup):
    class _Stuck(_Session):
        async def invalidate(self):
            self.released.append("invalidate")
            try:
                await asyncio.sleep(30.0)
            except asyncio.CancelledError:
                self.cancelled_ops.append("invalidate")
                raise

    db = _Stuck(edges=AI_EDGES, error=RuntimeError("x"), rollback_delay=30.0)
    out, elapsed = await _timed(tcr.attach_theme_collection_refs(
        [story_bundle("story:ai", AI_IDS)], published=published((AI_CID, 18)),
        budget_seconds=0.05, read_snapshot=_Snapshots(SNAPS), session_factory=factory(db),
    ))
    assert elapsed < 10.0 and reason_of(out[0]) == tcr.READ_FAILED
    _, tail_elapsed = await _timed(_drain_abandoned())
    assert tail_elapsed < 10.0
    assert db.released == ["rollback", "invalidate"]
    assert db.cancelled_ops == ["rollback", "invalidate"]
    assert tcr._abandoned_reads == set()


async def test_cancelling_the_request_cancels_the_read_and_still_releases_it(short_cleanup):
    db = _Session(edges=AI_EDGES, delay=5.0)
    task = asyncio.ensure_future(tcr.attach_theme_collection_refs(
        [story_bundle("story:ai", AI_IDS)], published=published((AI_CID, 18)),
        budget_seconds=0.25, read_snapshot=_Snapshots(SNAPS), session_factory=factory(db),
    ))
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await _drain_abandoned()
    assert db.released == ["rollback", "close"]


async def test_a_stalled_publication_read_returns_could_not_tell_inside_its_budget(short_cleanup):
    tcr._reset_published_cache_for_tests()
    db = _Session(published=[(AI_CID, "ai", 18)], delay=30.0, rollback_delay=30.0)
    got, elapsed = await _timed(
        tcr.read_published_themes(budget_seconds=0.05, session_factory=factory(db))
    )
    assert got is None and elapsed < 10.0, elapsed
    # Could-not-tell is never cached: the next request reads again, and a
    # healthy read is believed at once.
    fresh = _Session(published=[(AI_CID, "ai", 19)])
    got = await tcr.read_published_themes(max_age_seconds=5, session_factory=factory(fresh))
    assert got.revision_of(AI_CID) == 19 and len(fresh.statements) == 1
    await _drain_abandoned()
    assert db.released == ["rollback", "invalidate"]
    assert db.cancelled_ops == ["execute", "rollback"]
    tcr._reset_published_cache_for_tests()


async def test_the_publication_read_draws_only_the_requests_remaining_budget():
    tcr._reset_published_cache_for_tests()
    db = _Session(published=[(AI_CID, "ai", 18)])
    make = factory(db)
    assert await tcr.read_published_themes(budget_seconds=0.0, session_factory=make) is None
    assert make.calls == 0 and db.statements == []
    tcr._reset_published_cache_for_tests()


# ---------------------------------------------------------------------------
# Published read + the cache key (publication/revision changes invalidate)
# ---------------------------------------------------------------------------


async def test_the_published_read_is_one_statement_on_its_own_session_over_registry_slugs():
    tcr._reset_published_cache_for_tests()
    db = _Session(published=[(AI_CID, "ai", 18)])
    make = factory(db)
    got = await tcr.read_published_themes(session_factory=make)
    assert got == tcr.PublishedThemes((tcr.PublishedTheme(AI_CID, "ai", 18),))
    (sql, params), = db.statements
    assert make.calls == 1 and db.released == ["close"]
    assert "publication_state = :published" in sql and "membership_revision" in sql
    assert params == {"published": "published", "slugs": sorted(td.REGISTRY)}


async def test_a_failed_published_read_means_no_cache_and_no_links():
    tcr._reset_published_cache_for_tests()
    db = _Session(error=RuntimeError('column "publication_state" does not exist'))
    assert await tcr.read_published_themes(session_factory=factory(db)) is None
    assert db.released == ["rollback", "close"]
    assert tcr.compose_collections_fingerprint("abc", None) == "abc"


async def test_the_published_read_is_reused_for_at_most_five_seconds():
    tcr._reset_published_cache_for_tests()
    first = _Session(published=[(AI_CID, "ai", 18)])
    await tcr.read_published_themes(max_age_seconds=60, session_factory=factory(first))
    second = _Session(published=[(AI_CID, "ai", 19)])
    assert (await tcr.read_published_themes(
        max_age_seconds=5, session_factory=factory(second)
    )).revision_of(AI_CID) == 18
    assert second.statements == []
    third = _Session(published=[(AI_CID, "ai", 19)])
    assert (await tcr.read_published_themes(
        max_age_seconds=0, session_factory=factory(third)
    )).revision_of(AI_CID) == 19
    tcr._reset_published_cache_for_tests()


@pytest.mark.parametrize("collections", [None, "f00d"])
def test_nothing_published_keeps_the_cache_key_byte_identical(collections):
    for pub in (None, tcr.PublishedThemes()):
        assert tcr.compose_collections_fingerprint(collections, pub) == collections
    base = dict(limit=20, offset=0, event_pct=0.15)
    assert feed_response_cache_key(
        **base, collections=tcr.compose_collections_fingerprint(collections, tcr.PublishedThemes())
    ) == feed_response_cache_key(**base, collections=collections)


def test_every_publication_or_revision_change_is_a_different_cache_key():
    base = dict(limit=20, offset=0, event_pct=0.15)
    states = [
        tcr.PublishedThemes(),
        published((AI_CID, 18)),
        published((AI_CID, 19)),                    # assembly / correction bump
        published((AI_CID, 19), (OSCARS_CID, 7)),   # a second publish
        published((OSCARS_CID, 7)),                 # ai withdrawn
    ]
    keys = {
        feed_response_cache_key(
            **base, collections=tcr.compose_collections_fingerprint(c, s)
        )
        for s in states for c in (None, "f00d")
    }
    assert len(keys) == len(states) * 2


def test_enabled_only_on_discover_with_futures_while_the_reader_serves(monkeypatch):
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    assert tcr.theme_collection_refs_enabled(mode=None, include_futures=True)
    assert tcr.theme_collection_refs_enabled(mode="discover", include_futures=True)
    assert not tcr.theme_collection_refs_enabled(mode="sports", include_futures=True)
    assert not tcr.theme_collection_refs_enabled(mode=None, include_futures=False)
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "false")
    assert not tcr.theme_collection_refs_enabled(mode=None, include_futures=True)


# ---------------------------------------------------------------------------
# The route mount (structure the unit doubles cannot see)
# ---------------------------------------------------------------------------

FEED = Path(__file__).resolve().parents[1] / "app" / "routes" / "feed.py"


def _get_feed_source() -> str:
    from app.routes import feed

    return textwrap.dedent(inspect.getsource(feed.get_feed))


def test_the_mount_runs_on_the_full_deck_before_the_pin_and_the_slice():
    """After the hub cards are placed, before the build's pin/seating takes its
    bodies (`_served_items = feed_items`), before the edition token, and before
    the page base stores the deck every later page is cut from."""
    src = _get_feed_source()
    attach = src.index("attach_theme_collection_refs(\n")
    assert src.count("attach_theme_collection_refs(\n") == 1
    assert src.index("await add_feed_collections(") < attach
    assert attach < src.index("_served_items = feed_items")
    assert attach < src.rindex("feed_edition_token(feed_items")
    assert attach < src.index('_page_base_body["items"] = feed_items')


def test_the_cache_key_and_the_cache_gate_carry_the_published_themes():
    src = _get_feed_source()
    at = src.index("_cache_shape = dict(")
    shape = src[at: src.index(")", at)]
    assert "collections=_collections_key," in shape
    gate = src[:at]
    assert (
        "_collections_key = compose_collections_fingerprint(\n"
        "            _effective_collections_fp,\n"
        "            _published_themes,\n"
        "            theme_unavailable=(_theme_refs_enabled and _published_themes is None),\n"
        "        )"
    ) in gate
    # #13350: an unreadable publication state must keep the feed cache enabled
    # under an isolated `unverified` key instead of gating it to disabled.
    assert "_published_themes is not None)" not in gate
    assert "_collections_fingerprint is not None)" not in gate


def test_the_route_hands_neither_read_its_own_session_and_bounds_the_publication_read():
    """The review's P1: the publication read sits before the cache gate, so it
    must draw the request's remaining budget; and neither theme read may run on
    the request's session (a cancelled statement would leave it aborted)."""
    src = _get_feed_source()
    at = src.index("await read_published_themes(")
    call = src[at: src.index(")\n", at)]
    assert "budget_seconds=_feed_budget_remaining_s()" in call
    assert "db" not in call.replace("budget", "")
    at = src.index("attach_theme_collection_refs(\n")
    call = src[at: src.index(")\n", at)]
    assert "budget_seconds=_feed_budget_remaining_s()" in call
    assert "db," not in call
    assert "db" not in inspect.signature(tcr.attach_theme_collection_refs).parameters
    assert "db" not in inspect.signature(tcr.read_published_themes).parameters


def test_the_route_never_imports_the_producer_or_calls_an_llm_here():
    tree = ast.parse(Path(tcr.__file__).read_text())
    imported = {
        (n.module or "") for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
    } | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any("theme_assembly" in m or "openai" in m or "llm" in m for m in imported)

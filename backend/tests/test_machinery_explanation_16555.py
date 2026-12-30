"""Synthetic #16555 ladder and contender cards, from the real producer to React."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.utils import roundup_containers as rc
from app.utils.collection_explanation_cache import (
    DISCOVER_COLLECTION_EXPLANATIONS_ENV as SWITCH,
    clear_explanation_memory_cache_for_tests,
)
from app.utils.container_machinery import produce_container_machinery
from app.utils.graded_card import rendered_percent
from app.utils.source_mark import quote_source_mark
from scripts.write_comparison_captions import main, write_machinery_caption

NOW = datetime(2020, 6, 1, 12, tzinfo=UTC)
WIRE = Path(__file__).resolve().parents[2] / "contracts/machinery_explanations.json"
KEY = "machinery_explanation"


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    monkeypatch.setattr(rc, "datetime", Clock)
    monkeypatch.setenv(SWITCH, "true")
    clear_explanation_memory_cache_for_tests()
    yield
    clear_explanation_memory_cache_for_tests()


async def spotlight(ladder, variant=0):
    slug = "machinery-launches" if ladder else "machinery-festival"
    title = (
        "How many launches will Skyloom complete?"
        if ladder
        else "Which films will make the shortlist?"
    )
    names = (
        ["10+", "20+", "30+"]
        if ladder
        else ["Violet Kite", "Autumn Glass", "Paper Haze"]
    )
    prices = [0.998, 0.565, 0.003] if ladder else [0.815, 0.625, 0.145]
    market = dict(
        id=101 + variant,
        name=title,
        status="open",
        source="kalshi",
        volume=50000,
        mutually_exclusive=False,
        outcome_count=3,
        top_outcomes=[],
    )
    for index, (name, p) in enumerate(zip(names, prices)):
        mark = quote_source_mark(
            [
                dict(
                    key="kalshi",
                    probability=p,
                    observed_at=NOW - timedelta(minutes=variant + index),
                )
            ]
        )
        market["top_outcomes"].append(
            dict(
                id=40 + index,
                name=name,
                probability=p,
                rendered_percent=rendered_percent(p),
                unfloored_percent=rendered_percent(p),
                observed_at=mark["sources"][0]["observed_at"],
                source_mark=mark,
            )
        )
    definition = dict(
        slug=slug,
        name=title,
        category="culture",
        kicker="SPACE" if ladder else "FILM",
        footer="Market chances",
        rule={
            "sections": [
                dict(
                    key="titles",
                    title="Outlook",
                    atom_query=dict(kind="markets", independent_outcomes=True),
                )
            ]
        },
    )
    members = await produce_container_machinery(
        {"markets": [market]}, definition, now=NOW
    )
    producer = rc.RoundupProducer(slug=slug, name=title, produce=lambda _: members)
    item = {"slug": slug, "feed_item": rc.compose_roundup_feed_item(producer, members)}
    return producer, members, item


def card(feed):
    return feed["data"]["roundup"]["machinery_card"]


def member(feed):
    return feed["data"]["items"][0]["data"]


@pytest.mark.asyncio
async def test_saved_writer_and_both_real_surfaces(monkeypatch, tmp_path):
    cases = [await spotlight(ladder) for ladder in (True, False)]
    source = tmp_path / "saved.json"
    out = tmp_path / "written.json"
    source.write_text(
        json.dumps(dict(saved_at=NOW.isoformat(), collections=[c[2] for c in cases]))
    )
    main(["--source-file", str(source), "--machinery", "--out", str(out)])
    report = json.loads(out.read_text())
    assert report["with_caption"] == 2
    wire = []
    for producer, members, item in cases:
        saved = write_machinery_caption(item, now=NOW)["caption"]
        assert saved and saved["commentary"].count(".") == 2
        monkeypatch.setattr(
            "app.utils.collection_explanation_cache.read_collection_explanation_cached_nowait",
            lambda slug: saved,
        )
        monkeypatch.delenv(SWITCH)
        assert KEY not in card(rc.compose_roundup_feed_item(producer, members))
        assert KEY not in rc.compose_roundup_container(producer, members)
        monkeypatch.setenv(SWITCH, "true")
        feed = rc.compose_roundup_feed_item(producer, members)
        hub = rc.compose_roundup_container(producer, members)
        assert card(feed)[KEY] == hub[KEY] == saved
        assert rc._copy_roundup_hit(feed, hub) == (feed, hub)
        monkeypatch.delenv(SWITCH)
        off_feed, off_hub = rc._copy_roundup_hit(feed, hub)
        assert KEY not in card(off_feed) and KEY not in off_hub
        monkeypatch.setenv(SWITCH, "true")
        wire.append({"feed": feed, "hub": hub})
        for text in (
            "Gap is 4. Watch it.",
            "Top. Bottom.",
            "Ten points ahead. More than half.",
            "Only one can win. It leads.",
            "Chances overlap. 40% today.",
        ):
            forged = {**saved, "commentary": text}
            monkeypatch.setattr(
                "app.utils.collection_explanation_cache.read_collection_explanation_cached_nowait",
                lambda slug: forged,
            )
            assert KEY not in card(rc.compose_roundup_feed_item(producer, members))
            assert KEY not in rc.compose_roundup_container(producer, members)
    snapshot = json.loads(json.dumps(wire))
    assert snapshot == json.loads(WIRE.read_text())


def damage(rows, quotes, pos, case):
    row, quote = rows[pos], quotes[pos]
    if case == 0:
        rows.pop(pos)
    elif case == 1:
        quotes.pop(pos)
    elif case == 2:
        other = (pos + 1) % len(rows)
        rows[pos], rows[other] = rows[other], rows[pos]
    elif case == 3:
        quote["probability"] += 0.0001
    elif case == 4:
        row["probability"] += 0.0001
    elif case == 5:
        row["unfloored_percent"] += 1
    elif case == 6:
        quote["observed_at"] = None
    elif case == 7:
        row.pop("observed_at")
    elif case == 8:
        quote["source_mark"]["state"] = "blended"
    elif case == 9:
        quote["is_winner"] = True
    elif case == 10:
        row["outcome_id"] = rows[(pos + 1) % 3]["outcome_id"]
    elif case == 11:
        quote["name"] += "?"
    elif case == 12:
        quote["rendered_percent"] += 2
    elif case == 13:
        quote["source_mark"]["sources"][0]["probability"] += 0.0001
    else:
        stamp = (
            (NOW + timedelta(hours=-6 if case == 14 else 1))
            .isoformat()
            .replace("+00:00", "Z")
        )
        for side in (quote, row):
            side["observed_at"] = stamp
            side["source_mark"]["sources"][0]["observed_at"] = stamp
    quote["last_updated"] = quote["price_observed_at"] = NOW.isoformat()


@pytest.mark.asyncio
@pytest.mark.parametrize("ladder", [True, False])
async def test_generation_and_warm_reads_reject_damaged_legs(ladder):
    for variant in range(24):
        producer, members, clean = await spotlight(ladder, variant)
        saved = write_machinery_caption(clean, now=NOW)["caption"]
        assert saved
        original = rc.compose_roundup_container(producer, members)
        original[KEY] = saved
        for pos in range(3):
            for case in range(16):
                item = deepcopy(clean)
                feed = item["feed_item"]
                damage(card(feed)["rows"], member(feed)["top_outcomes"], pos, case)
                assert write_machinery_caption(item, now=NOW)["caption"] is None, (
                    case,
                    pos,
                )
                card(feed)[KEY] = saved
                hub = deepcopy(original)
                section = hub["sections"][0]
                damage(
                    section["visual_block"]["items"][0]["outcomes"],
                    section["members"][0]["card"]["top_outcomes"],
                    pos,
                    case,
                )
                served, page = rc._copy_roundup_hit(feed, hub)
                assert KEY not in card(served) and KEY not in page, (case, pos)
                assert KEY in card(feed) and KEY in hub


@pytest.mark.asyncio
async def test_bound_order_and_same_percent_drift_even_when_every_surface_agrees():
    producer, members, item = await spotlight(True)
    feed = item["feed_item"]
    saved = write_machinery_caption(item, now=NOW)["caption"]
    assert saved
    card(feed)[KEY] = saved
    source = member(feed)["top_outcomes"]
    source.reverse()
    assert KEY not in card(rc._copy_roundup_hit(feed, None)[0])
    source.reverse()
    for row in (source[1], card(feed)["rows"][1]):
        row["probability"] = row["source_mark"]["sources"][0]["probability"] = 0.5651
    feed["data"]["roundup"]["rows"][1]["probability"] = 0.5651
    assert write_machinery_caption(item, now=NOW)["caption"]
    assert KEY not in card(rc._copy_roundup_hit(feed, None)[0])


@pytest.mark.asyncio
async def test_the_writer_requires_comparable_targets_and_complete_single_source_proof():
    _, _, item = await spotlight(True)
    assert (
        write_machinery_caption(item, now=NOW + timedelta(hours=5, minutes=58))[
            "caption"
        ]
        is None
    )
    assert write_machinery_caption(item, now=NOW + timedelta(hours=5, minutes=57))[
        "caption"
    ]
    for defect in (
        "exclusive",
        "source",
        "page",
        "coverage",
        "units",
        "order",
        "tie",
        "revision",
    ):
        broken = deepcopy(item)
        feed = broken["feed_item"]
        market = member(feed)
        quote = market["top_outcomes"][1]
        row = card(feed)["rows"][1]
        bar = feed["data"]["roundup"]["rows"][1]
        if defect == "exclusive":
            market["mutually_exclusive"] = True
        if defect == "source":
            market["source"] = "other"
        if defect == "page":
            market["member_page_numbers"]["by_outcome_id"][41] = 56
        if defect == "coverage":
            market["outcome_count"] += 1
        if defect in ("units", "order"):
            quote["name"] = row["name"] = bar["label"] = (
                "20+ tons" if defect == "units" else "40+"
            )
        if defect == "tie":
            for leg in (quote, row, bar):
                leg.update(
                    probability=0.998, rendered_percent=99, unfloored_percent=100
                )
            for leg in (quote, row):
                leg["source_mark"]["sources"][0]["probability"] = 0.998
            market["member_page_numbers"]["by_outcome_id"][41] = 99
        if defect == "revision":
            for leg in (quote, row):
                leg["source_mark"]["sources"][0]["observed_at"] = None
                leg["last_updated"] = leg["observed_at"]
        assert write_machinery_caption(broken, now=NOW)["caption"] is None, defect


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", [True, False])
async def test_screened_trade_proof_survives_the_detail_projection(
    monkeypatch, missing
):
    """A recent row revision cannot stand in for the trade on the middle rung."""
    from unittest.mock import AsyncMock, MagicMock
    from types import SimpleNamespace

    from app.routes import futures
    from app.utils.futures_price_screen import MarketPriceScreen
    from app.utils.generic_market_history import TRADE_EXECUTION_TIER, VenuePoint
    from tests.test_feed_phantom_midpoint_suppression import _Market, _Outcome
    from tests.test_futures_verified_title_9387 import _at

    quotes, trades = [], {}
    for i, p in enumerate((0.82, 0.565, 0.14)):
        o = _Outcome(310 + i, f"{10*(i+1)}+", p, bid=p - 0.01, ask=p + 0.01)
        o.last_updated, o.resolution_source, o.is_winner = NOW, None, None
        o.current_american_odds = o.opening_american_odds = o.price_changed_at = None
        quotes.append(o)
        if not missing or i != 1:
            trades[o.id] = VenuePoint(
                NOW - timedelta(minutes=7), p, tier=TRADE_EXECUTION_TIER
            )
    market = _Market(
        90,
        "How many launches will Skyloom complete?",
        "technology",
        quotes,
        mutually_exclusive=False,
    )
    market.source, market.market_type, market.volume = "kalshi", "field", 50000
    market.description = market.liquidity = market.settled_at = market.event_id = None
    market.category_tags = []
    market.created_at = market.commence_time = NOW - timedelta(days=1)
    market.updated_at, market.resolution_date = NOW, NOW + timedelta(days=60)
    sql = MagicMock()
    sql.all.return_value = [(market.id, market.name, market.volume)]
    sql.unique.return_value.scalars.return_value.all.return_value = [market]
    db = AsyncMock()
    db.execute.side_effect = [sql, sql, MagicMock()]
    for method, value in (
        (
            "withheld_price_outcome_ids_for_markets",
            {market.id: MarketPriceScreen(trades=trades)},
        ),
        ("_fleet_newest_observation", NOW),
        ("_resolve_verified_title", SimpleNamespace(reason="fixture")),
        ("out_legs_by_market", {}),
    ):
        monkeypatch.setattr(futures, method, AsyncMock(return_value=value))
    definition = dict(
        slug="machinery-launches",
        name=market.name,
        category="technology",
        rule={
            "sections": [
                {
                    "key": "launch",
                    "atom_query": {"kind": "markets", "independent_outcomes": True},
                }
            ]
        },
    )
    with _at(NOW):
        members = await produce_container_machinery(db, definition, now=NOW)
    producer = rc.RoundupProducer(
        slug=definition["slug"], name=market.name, produce=lambda _: members
    )
    feed = rc.compose_roundup_feed_item(producer, members)
    rows = member(feed)["top_outcomes"]
    assert [row["observed_at"] for row in rows] == [
        None if missing and row["id"] == 311 else "2020-06-01T11:53:00Z" for row in rows
    ]
    item = {"slug": producer.slug, "feed_item": feed}
    assert bool(write_machinery_caption(item, now=NOW)["caption"]) != missing

"""Identity selectors for the nightly event proposer (#12288).

A label explains a selection but never establishes membership. In particular
the option ids in #13903 are an unordered set, not a roster of title subjects.
"""

from __future__ import annotations

import json
import re
from abc import abstractmethod
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from datetime import date
from typing import Any, Protocol

from sqlalchemy import select

from app.utils.cu_frame import normalize_horizon_kind, normalize_measure
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY
from app.utils.grouping_families import kalshi_series_code

_MAX_ENTITIES = 24_000
Market = dict[str, Any]
EVENT_HUB_SLUG = re.compile(r"event-[0-9a-f]{20}")


class EventHubReader(Protocol):
    """Discover, Search and detail share the same verified edition."""

    @abstractmethod
    def enabled(self) -> bool:
        """Check the current publication switch and licence."""

    @abstractmethod
    async def published_hubs(
        self, *, slug: str | None = None, budget: float = 0.3
    ) -> list[dict]:
        """Return verified editions within the caller's time budget."""

    @abstractmethod
    def summary(self, page: dict) -> dict:
        """Build the shared Discover and Search summary for an edition."""


# The API wires the selector after routes load. Standalone readers without
# a provider cannot advertise a page. The provider checks its licence per read.
hub_reader: EventHubReader | None = None


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _id(value: Any) -> str:
    if type(value) is int and value > 0:
        return str(value)
    return _text(value)


def _frame(market: Market) -> Mapping[str, Any]:
    meta = _mapping(market.get("market_metadata"))
    profile = _mapping(meta.get(DISCOVER_LLM_METADATA_KEY) or meta.get("cu_profile"))
    if profile.get("frame_drop_reason") or profile.get("frame_slot_drops"):
        return {}
    return _mapping(market.get("frame") or profile.get("frame"))


def _links(market: Market) -> Iterator[tuple[str, int]]:
    meta = _mapping(market.get("market_metadata"))
    links = _mapping(meta.get(ENTITY_LINKS_METADATA_KEY))
    if not _text(links.get("batch")):
        return
    for slot, role in (("title", "title"), ("options", "option")):
        ids = links.get(slot)
        if isinstance(ids, list):
            for entity_id in ids:
                if type(entity_id) is int and 0 < entity_id <= 2_147_483_647:
                    yield role, entity_id


async def enrich_event_relations(session: Any, markets: list[Market]) -> None:
    """Two bounded batch lookups at most, never one lookup per contract."""
    from app.models.models import Entity, Event

    ids: set[int] = set()
    event_ids: set[int] = set()
    for market in markets:
        ids.update(eid for _, eid in _links(market))
        event_id = market.get("event_id")
        if type(event_id) is int and event_id > 0:
            event_ids.add(event_id)
        if len(ids) + len(event_ids) > _MAX_ENTITIES:
            raise ValueError("event proposer entity budget exceeded")

    entities = {}
    if ids:
        query = select(Entity.id, Entity.kind, Entity.canonical_name).where(
            Entity.id.in_(sorted(ids))
        )
        entities = {r["id"]: r for r in (await session.execute(query)).mappings()}
    events = {}
    if event_ids:
        # The futures timestamp may be the listing or closing time. Only
        # the linked event can prove a game clock and its current state.
        event_query = select(
            Event.id,
            Event.commence_time,
            Event.status,
            Event.away_team_name,
            Event.home_team_name,
        ).where(Event.id.in_(sorted(event_ids)))
        events = {r["id"]: r for r in (await session.execute(event_query)).mappings()}

    for market in markets:
        if frame := _frame(market):
            market["frame"] = dict(frame)
        links = set(_links(market))
        if links:
            market["market_entities"] = [
                dict(entities[eid], role=role)
                for role, eid in sorted(links)
                if eid in entities
            ]
        event_id = market.get("event_id")
        if event_id is not None:
            event = events.get(event_id) if type(event_id) is int else None
            market["event_status"] = event["status"] if event else "missing"
            if event:
                market["event_start"] = event["commence_time"].isoformat()
                market["event_title"] = (
                    f'{event["away_team_name"]} vs {event["home_team_name"]}'
                )


def _window(frame: Mapping[str, Any]) -> str:
    """Retain the precision of a dated CU frame. A month without a year repeats."""
    value = _text(frame.get("window_date"))
    suffix = {4: "-01-01", 7: "-01", 10: ""}.get(len(value))
    if suffix is not None:
        try:
            parsed = date.fromisoformat(value + suffix)
        except ValueError:
            # An impossible date cannot establish a shared edition.
            return ""
        if parsed.isoformat() == value + suffix:
            return value
    return ""


def _relation(m: Market) -> tuple[tuple[str, ...], str] | None:
    meta = _mapping(m.get("market_metadata"))
    frame = _frame(m)
    window = _window(frame)
    edition = _id(m.get("season") or meta.get("season")) or window
    source = _text(m.get("source")).casefold()
    group = _text(m.get("group_id"))
    provider = _id(meta.get("polymarket_event_id") or meta.get("kalshi_event_ticker"))
    if provider and group and group != f"{source}:{provider}":
        return None
    if (meta.get("polymarket_event_id") and source != "polymarket") or (
        meta.get("kalshi_event_ticker") and source != "kalshi"
    ):
        return None

    # A series can contain several different game ids and measurements.
    series = _id(
        m.get("series_id")
        or meta.get("series_id")
        or meta.get("series_ticker")
        or meta.get("kalshi_series_ticker")
    )
    if series and edition:
        label = _text(
            m.get("series_title") or meta.get("series_title") or meta.get("competition")
        )
        if label:
            return (
                "series",
                "" if m.get("series_id") else source,
                series,
                edition,
            ), label

    anchors: dict[str, dict[str, str]] = defaultdict(dict)
    linked = m.get("market_entities")
    for entity in linked if isinstance(linked, (tuple, list)) else ():
        if not isinstance(entity, Mapping) or entity.get("role") != "title":
            continue
        kind = _text(entity.get("kind"))
        eid, name = _id(entity.get("id")), _text(entity.get("canonical_name"))
        if eid and name:
            anchors[kind][eid] = name
    if edition and len(anchors["event_concept"]) == 1:
        eid, name = next(iter(anchors["event_concept"].items()))
        return ("concept", eid, edition), name

    title = _text(m.get("event_title") or meta.get("event_title"))
    event = _id(m.get("event_id"))
    if event:
        return ("event", event), title

    # On Polymarket every child shares the parent's event identity,
    # including children without a title link or with another measure.
    venue_event = group or (f"{source}:{provider}" if provider else "")
    if source == "polymarket" and venue_event:
        return ("provider", source, venue_event), title

    # A competition alone could span years, games and different measures.
    # Match its CU siblings only within the same venue product and window.
    measure = normalize_measure(frame.get("measure"))
    horizon = normalize_horizon_kind(frame.get("horizon_kind"))
    if (
        not anchors["event_concept"]
        and window
        and measure
        and horizon
        and len(anchors["competition"]) == 1
    ):
        eid, name = next(iter(anchors["competition"].items()))
        product = group or provider
        if source == "kalshi":
            product = (
                kalshi_series_code(provider or _text(m.get("external_id"))) or product
            )
        return ("competition", eid, source, product, measure, horizon, window), name

    if source and venue_event:
        return ("provider", source, venue_event), title
    return None


def event_groups(markets: Iterable[Market]) -> Iterator[tuple[str, str, list[Market]]]:
    """Yield disjoint groups from the caller's uncovered, eligible snapshot."""
    unique: dict[int, Market | None] = {}
    for market in markets:
        mid = market.get("id")
        if type(mid) is int and mid > 0:
            unique[mid] = None if mid in unique else market

    groups: dict[tuple[str, ...], list[Market]] = defaultdict(list)
    labels: dict[tuple[str, ...], set[str]] = defaultdict(set)
    for mid in sorted(unique):
        market = unique[mid]
        if not market:
            continue
        relation = _relation(market)
        if relation:
            key, label = relation
            groups[key].append(market)
            if label:
                labels[key].add(label)
    for key, members in sorted(groups.items()):
        if len(members) >= 2 and len(labels[key]) == 1:
            yield (
                json.dumps(key, separators=(",", ":")),
                next(iter(labels[key])),
                members,
            )

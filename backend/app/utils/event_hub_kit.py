"""Render a verified event selector as a hierarchy of existing Kit v1 cards."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from app.utils.container_presentation import market_destination
from app.utils.kit_container_page_builder import (
    _numeric_rung_sort_key,
    _parse_date_marker,
    _parse_iso_dt,
    _pct_display,
    _sorted_outcomes,
    _sources_count,
)
from app.utils.kit_v1_spec import (
    _make_kit_card,
    _mark_bar_single,
    _mark_number,
    _mark_tile,
    _mark_word,
    validate_kit_v1_card,
)
from app.utils.market_interestingness import score_market_interestingness
from app.utils.market_shape import classify_market_shape


def display_shape(market: dict) -> str:
    """Use the same shape for variety scoring and rendering."""
    meta = market.get("market_metadata")
    contract = meta.get("shape") if isinstance(meta, dict) else None
    winners = market.get("expected_winners")
    if isinstance(contract, dict) and winners is None:
        winners = contract.get("expected_winners")
    shape, _ = classify_market_shape(
        outcome_names=[
            str(o.get("name") or "") for o in market.get("outcomes") or () if isinstance(o, dict)
        ],
        expected_winners=winners if isinstance(winners, int) else None,
        source_kind=str(market.get("source_kind") or ""),
    )
    if shape in ("field", "duel") and (
        market.get("mutually_exclusive") is False or market.get("market_type") == "participation"
    ):
        return "participation"
    return shape


def _display(outcome: dict) -> str:
    return _pct_display(outcome["prob"], outcome["rendered_percent"])


def _row(market: dict, outcome: dict) -> dict:
    return {
        "id": f"{market['id']}-{outcome['id']}",
        "provenance": {"market_id": market["id"], "outcome_id": outcome["id"]},
        "route": {"kind": "market", "id": market["id"]},
    }


def _bar(market: dict, outcome: dict, label: str, *, hero=False, subtitle=None) -> dict:
    return {
        **_row(market, outcome),
        "marks": [
            _mark_word(label, width="flex", bold=hero, secondary_text=subtitle),
            _mark_bar_single(outcome["prob"]),
            _mark_number(
                outcome["rendered_percent"],
                _display(outcome),
                prominence="hero" if hero else "primary",
            ),
        ],
    }


def _start(market: dict) -> datetime | None:
    # A listing's commence_time can be the opening of trading, not the event.
    meta = market.get("market_metadata")
    game_start = meta.get("venue_game_start") if isinstance(meta, dict) else None
    return _parse_iso_dt(market.get("event_start") or game_start)


def _grid(markets: list[dict], width: int) -> dict:
    rows = []
    for market in markets:
        start = _start(market) if width == 2 else None
        time = None
        if start:
            time = start.astimezone(ZoneInfo("America/Los_Angeles")).strftime(
                "%b %-d · %-I:%M %p PT"
            )
        rows.append(
            {
                "id": str(market["id"]),
                "leading": [
                    _mark_word(market["name"], width="flex", bold=True, secondary_text=time)
                ],
                "cells": [
                    {
                        **_row(market, option),
                        "column_key": str(index),
                        "marks": [
                            _mark_tile(
                                shade=option["prob"],
                                top_label=option["name"],
                                center_label=_display(option),
                            )
                        ],
                    }
                    for index, option in enumerate(market["options"][:width])
                ],
            }
        )
    return {
        "row_layout": "stacked_cells",
        "show_column_headers": False,
        "columns": [{"key": str(i), "label": str(i + 1)} for i in range(width)],
        "rows": rows,
    }


def _comparison(market: dict, now: datetime) -> dict:
    options = market["options"]
    if market["shape"] == "quantity":
        keys = [_numeric_rung_sort_key(o["name"]) for o in options]
        if all(keys):
            options = [o for _, o in sorted(zip(keys, options), key=lambda pair: pair[0])]
        else:
            dates = [_parse_date_marker(o["name"], default_year=now.year) for o in options]
            if all(dates):
                options = [
                    o for _, o in sorted(zip(dates, options), key=lambda pair: pair[0]["sort_dt"])
                ]
    return {
        "scale": {
            "scale_kind": "percent",
            "unit": "%",
            "min": 0,
            "max": 100,
            "ticks": [{"x": x, "label": f"{x}%"} for x in (0, 50, 100)],
        },
        "series": [
            {
                **_row(market, o),
                "leading": [_mark_word(o["name"], width="flex")],
                "marks": [
                    _mark_bar_single(o["prob"], width="flex"),
                    _mark_number(o["rendered_percent"], _display(o)),
                ],
            }
            for o in options
        ],
    }


def _entities(market: dict, role: str):
    links = market.get("market_entities")
    for link in links if isinstance(links, (list, tuple)) else ():
        if not isinstance(link, dict) or link.get("role") != role:
            continue
        eid, name = link.get("id"), link.get("canonical_name")
        if type(eid) is int and eid > 0 and isinstance(name, str) and name.strip():
            yield eid, name.strip()


def _related(rows: list[dict], claims: list[dict]) -> list[dict]:
    # A #13903 link identifies a subject, never an option's position or price.
    appearances = defaultdict(dict)
    for m in rows:
        for key in _entities(m, "option"):
            appearances[key][m["id"]] = m["name"]
    items = []
    for m in claims:
        linked = sorted(
            (key[1], name)
            for key in _entities(m, "title")
            for mid, name in appearances.get(key, {}).items()
            if mid != m["id"]
        )
        subtitle = f"{linked[0][0]} also appears in {linked[0][1]}" if linked else None
        items.append(_bar(m, m["options"][0], m["name"], subtitle=subtitle))
    if claims:
        return items
    # With no separate claims, index recurring subjects without counting the
    # same markets twice. The bars show counts, never inferred probabilities.
    for (eid, name), refs in sorted(appearances.items(), key=lambda p: (-len(p[1]), p[0])):
        if len(refs) > 1:
            items.append(
                {
                    "id": f"entity-{eid}",
                    "referenced_market_ids": sorted(refs),
                    "marks": [
                        _mark_word(
                            name, width="flex", secondary_text=" · ".join(list(refs.values())[:2])
                        ),
                        _mark_bar_single(len(refs) / len(rows)),
                        _mark_word(f"{len(refs)} of {len(rows)}"),
                    ],
                }
            )
    return items[:6]


def build_event_page(slug: str, title: str, markets: list[dict], now: datetime) -> dict | None:
    """Use only verified market and option identities. Each market owns one place."""
    rows = []
    for market in markets:
        shape = display_shape(market)
        if shape == "unshaped":
            return None
        if shape == "participation":
            market = {**market, "mutually_exclusive": False}
        options = _sorted_outcomes(market)
        names = {" ".join(o["name"].casefold().split()) for o in options}
        if "" in names or len(names) != len(market["outcomes"]):
            return None
        if shape != "claim" and names.intersection({"yes", "no"}):
            return None
        if shape == "claim":
            options = [o for o in options if o["name"].casefold() == "yes"]
            if len(options) != 1:
                return None
        rows.append({**market, "shape": shape, "options": options})

    if len({m["id"] for m in rows}) != len(markets) or len(rows) < 2:
        return None

    def rank(m):
        inputs = {
            **m,
            "probability": m["options"][0]["prob"],
            "source_count": _sources_count(m),
            "movement_24h": m.get("max_movement_24h") or m.get("movement_24h"),
        }
        interest = score_market_interestingness(inputs, now=now).score
        return m["shape"] != "field", -len(m["options"]), -interest, m["id"]

    rows.sort(key=rank)
    headline, *others = rows
    sections = []
    members = []

    def add(level, variant, layout, heading, caption, group, body):
        sources = {m.get("source") for m in group or rows if m.get("source")}
        card = _make_kit_card(
            card_id=f"{slug}-{level}-{len(sections)}",
            layout=layout,
            variant=variant,
            kicker={
                "headline": "Featured market",
                "fields": "Fields",
                "comparisons": "Compare",
                "schedule": "Head to head",
                "related": "Related",
            }[level],
            common_headline=heading,
            stat_caption=caption,
            route_slug=slug,
            source_count=max(len(sources), *(_sources_count(m) for m in group or rows)),
            body=body,
        )
        sections.append({**card, "level": level, "market_ids": [m["id"] for m in group]})
        for m in group:
            top = m["options"][0]
            members.append(
                {
                    "id": m["id"],
                    "href": market_destination(m["id"])["web"],
                    "name": f"{m['name']} · {top['name']}",
                    "outcome_id": top["id"],
                    "probability": top["prob"],
                    "rendered_percent": top["rendered_percent"],
                }
            )

    lead = headline["options"][0]
    add(
        "headline",
        "field_leaders" if headline["shape"] == "field" else "featured_market",
        "stack",
        headline["name"],
        f"{lead['name']} at {_display(lead)}",
        [headline],
        {
            "items": [
                _bar(headline, o, o["name"], hero=i == 0)
                for i, o in enumerate(headline["options"][:3])
            ],
        },
    )
    fields = [m for m in others if m["shape"] == "field"]
    if fields:
        add(
            "fields",
            "field_podiums",
            "grid",
            "Top three by market",
            "Each row shows a separate market.",
            fields,
            _grid(fields, 3),
        )
    for m in others:
        if m["shape"] in ("quantity", "participation"):
            multi = m["shape"] == "participation"
            add(
                "comparisons",
                "shared_scale",
                "axis",
                m["name"],
                "Chance for each outcome." if multi else "Chance at each level.",
                [m],
                _comparison(m, now),
            )
    duels = [m for m in others if m["shape"] == "duel"]
    if duels:
        duels.sort(key=lambda m: (_start(m) is None, _start(m), m["id"]))
        add(
            "schedule",
            "matchup_strip",
            "grid",
            "Matchups side by side",
            "Both sides of each market.",
            duels,
            _grid(duels, 2),
        )
    claims = [m for m in others if m["shape"] == "claim"]
    items = _related(rows, claims)
    if claims:
        add(
            "related",
            "related_claims",
            "stack",
            "Related markets",
            "Chance of a yes for each market.",
            claims,
            {"items": items},
        )
    elif items:
        add(
            "related",
            "recurring_entities",
            "stack",
            "Across the markets",
            "How many markets list each name.",
            [],
            {"items": items},
        )
    if len(members) != len(markets) or any(not validate_kit_v1_card(s)[0] for s in sections):
        return None
    return {
        "kit_page_version": 1,
        "state": "preview",
        "slug": slug,
        "title": title,
        "kicker": "Event",
        "caption": f"{len(members)} open markets",
        "snapshot_captured_at": now.isoformat(),
        "covered_market_ids": sorted(m["id"] for m in members),
        "members": members,
        "market_count": len(members),
        "section_count": len(sections),
        "sections": sections,
        "variants": list(dict.fromkeys(s["variant"] for s in sections)),
    }

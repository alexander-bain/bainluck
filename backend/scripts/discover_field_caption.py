"""Offline Discover copy for a complete, proved single-winner field (#16555).

The saved collection supplies the displayed rows and an independent market-page
snapshot in 'field'. Neither a near-100 sum nor mutually_exclusive proves the
rule. Never invent a cause for the order or borrow a name from the title.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from math import fsum
from typing import Any

from app.utils.collection_explanation_cache import explanation_repeats_card_numbers
from app.utils.comparison_caption import (
    COMPARISON_KIND,
    FIELD_MAX_AGE,
    field_readings,
    live_rows,
)
from app.utils.comparison_caption_writer import (
    MAX_RECORD_AGE,
    MIN_GAMES,
    MIN_GAP,
    MIN_RECORD_GAP,
    _can_be_named,
)
from app.utils.futures_unsupported_price import market_is_proved_exclusive_field
from app.utils.grouping_captions import sanitize_grouping_caption


def _matches_market(field, readings, now):
    if (
        not isinstance(field, Mapping)
        or not field.get("id")
        or field.get("status") != "open"
        or field.get("field_price_coverage_incomplete")
        or field.get("is_settled")
        or field.get("settled")
        or field.get("resolution_source")
        or field.get("mutually_exclusive") is False
        or not isinstance(field.get("market_metadata"), Mapping)
        or not isinstance(field["market_metadata"].get("shape"), Mapping)
        or field["market_metadata"]["shape"].get("outcome_relation") != "competitors"
        or field.get("outcome_count") != len(readings)
        or not isinstance(field.get("outcomes"), list)
        or not market_is_proved_exclusive_field(
            field.get("market_type"), field.get("market_metadata")
        )
    ):
        return False
    # Match the whole market page by id, without relying on order or renormalizing.
    outcomes = field["outcomes"]
    if any(
        not isinstance(o, Mapping)
        or o.get("market_id", field["id"]) != field["id"]
        or o.get("outcome_id", o.get("id")) != o.get("id")
        for o in outcomes
    ):
        return False
    market_rows = [
        {
            **o,
            "market_id": field.get("id"),
            "outcome_id": o.get("id"),
            "label": o.get("name"),
        }
        for o in outcomes
    ]
    return field_readings(market_rows, now=now) == readings


def _leaders_record_date(item, members, now):
    """Optional standings keyed by the team's id, never by a display name."""
    records = item["records"]
    teams = {str(o["id"]): o.get("team_id") for o in item["field"]["outcomes"]}
    if (
        not isinstance(records, Mapping)
        or not all(type(team) is int and team > 0 for team in teams.values())
        or len(set(teams.values())) != len(members)
    ):
        return None
    leagues, dates, rates = set(), [], []
    for member in members:
        record = records.get(str(teams[member.id]))
        if not isinstance(record, Mapping):
            return None
        won, played, league = (
            record.get("won"),
            record.get("played"),
            record.get("league"),
        )
        try:
            date = datetime.fromisoformat(record["as_of"])
        except (KeyError, TypeError, ValueError):
            return None
        # Leave enough life for the entire six-hour reading window.
        if (
            not date.tzinfo
            or not timedelta(0) <= now - date <= MAX_RECORD_AGE - FIELD_MAX_AGE
            or type(won) is not int
            or type(played) is not int
            or not 0 <= won <= played
            or played < MIN_GAMES
            or not isinstance(league, str)
            or not league.strip()
        ):
            return None
        leagues.add(league)
        dates.append(date)
        rates.append(won / played)
    if len(leagues) != 1 or min(rates[:2]) - max(rates[2:]) < MIN_RECORD_GAP:
        return None
    return min(dates).isoformat()


def write_field_caption(item: Mapping[str, Any], *, now: datetime) -> dict[str, Any]:
    def refuse(reason):
        return {"caption": None, "why_not": reason}

    rows = item.get("rows")
    readings = field_readings(rows, now=now) if isinstance(rows, list) else None
    if not readings:
        return refuse("need fresh, dated readings for every distinct outcome")
    if not _matches_market(item.get("field"), readings, now):
        return refuse("need an exact match to a complete single-winner market")
    members = live_rows(rows)
    leader, runner = members[:2]
    if leader.shown - runner.shown < MIN_GAP:
        return refuse("no clear individual leader")
    leaders = members[:2] if "records" in item else members[:1]
    for member in leaders:
        if not _can_be_named(member) or not re.fullmatch(
            r"[^\W\d_]+(?:[ ’'-][^\W\d_]+)*", member.name
        ):
            return refuse("no safe name for a leader")

    # Require agreement on both sides of the comparison, before and after
    # rounding. The winning rule alone does not make a distorted book add up.
    chances = [row["probability"] for row in rows]
    others = sum(m.shown for m in members[1:])
    if not 0.99 <= fsum(chances) <= 1.01:
        return refuse("the field does not add up")
    as_of = None
    if "records" in item:
        as_of = _leaders_record_date(item, members, now)
        if not as_of or runner.shown - members[2].shown < MIN_GAP:
            return refuse(
                "need current records from one league supporting both leaders"
            )
        text = (
            f"{leader.name} and {runner.name} have the best chances to win. "
            "Both have won a larger share of their games than any other team here."
        )
    elif leader.shown >= 55 and others < 50:
        text = f"Only one entry can win. {leader.name} has a better chance than all the others combined."
    elif leader.shown <= 45 and others > 50:
        text = f"Only one entry can win. {leader.name} leads each rival, but the others together have a better chance."
    else:
        return refuse("too close to call against the rest of the field")
    checked = sanitize_grouping_caption(
        {"commentary": text, "figures": []}, members=rows
    )
    if not checked["caption"] or explanation_repeats_card_numbers(text):
        return refuse("the name or copy breaks a caption rule")
    return {
        "caption": {
            "kind": COMPARISON_KIND,
            "reason": "discover_field",
            "commentary": text,
            "leaders": [member.id for member in leaders],
            "facts_as_of": as_of,
            "last": [],
            "only": [str(r["outcome_id"]) for r in readings],
            "holds_over": 50 if not as_of and leader.shown > 50 else None,
            "readings": readings,
            "written_at": now.isoformat(),
        },
        "why_not": None,
    }

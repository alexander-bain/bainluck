"""Typed game-page props, standard NBA blends, and NFL contract holds.

The existing typed predicate reader owns player/stat/line parsing. Standard
NFL and protected contracts stay distinct. A cross-venue participation-rule
hold selects one book; it never averages the incompatible contracts.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable, Mapping

from app.utils.event_props_matrix import (
    STAT_TABLE,
    _team_forms,
    blend_mean,
    recent_live_prop_readings,
    type_prop_row,
)
from app.utils.latest_observation import blended_observed_at
from app.utils.source_mark import (
    _probability,
    fold_prop_source_marks,
    no_source_mark,
    quote_source_mark,
    settled_source_mark,
)

# Verified against the actual KXNFL parents and Polymarket event 1356913.
# Kept local to this slice: the DURING matrix's closed stat table is unchanged.
NFL_STATS = {
    "passing yards": "passing_yards",
    "passing touchdowns": "passing_touchdowns",
    "receiving yards": "receiving_yards",
    "rushing yards": "rushing_yards",
    "touchdowns": "touchdowns",
}
NFL_LABELS = {
    "passing_yards": "Passing Yards",
    "passing_touchdowns": "Passing Touchdowns",
    "receiving_yards": "Receiving Yards",
    "rushing_yards": "Rushing Yards",
    "touchdowns": "Touchdowns",
}
NBA_EXTRA_STATS = {
    "3-pointers made": "three_pointers_made",
}
NBA_EXTRA_LABELS = {
    "three_pointers_made": "3-Pointers Made",
}
_EXTRA_PROP_STATS = NFL_STATS | NBA_EXTRA_STATS
_LABELS = {r[0]: r[1] for r in STAT_TABLE} | NFL_LABELS | NBA_EXTRA_LABELS
_VERIFIED_PARTICIPATION_HOLDS = frozenset(
    {
        "passing_touchdowns",
        "receiving_yards",
        "rushing_yards",
        "touchdowns",
    }
)
_PROTECTED_SERIES = {
    "KXNFLPASSTDSPROT": "passing_touchdowns",
    "KXNFLRECYDSPROT": "receiving_yards",
    "KXNFLRSHYDSPROT": "rushing_yards",
    "KXNFLTDPROT": "touchdowns",
}


def select_standard_prop_rows(
    rows: list[dict], *, markets: Mapping[int, Any], sport_key: str | None
) -> tuple[list[dict], list[dict]]:
    """157-A: omit verified Protected contracts from every prop presentation.

    Select by the venue's series identity, not a name suffix or a successful
    player/stat parse. A Protected-only rung is also withheld; it never fills
    in for an absent standard contract. The caller runs this before copying
    DURING/AFTER inputs or folding prices. Separate diagnostics retain the
    original quote/grade evidence without adding a reader-facing prop row.
    """
    if sport_key != "americanfootball_nfl":
        return rows, []
    selected, withheld = [], []
    for row in rows:
        market = markets.get(row.get("_market_id"))
        ticker = getattr(market, "external_id", "") or ""
        if (
            getattr(market, "source", None) != "kalshi"
            or ticker.split("-", 1)[0] not in _PROTECTED_SERIES
        ):
            selected.append(row)
            continue
        withheld.append(
            {
                "reason": "protected_contract_not_standard",
                "contract_key": "kalshi_protected",
                "market_id": row.get("_market_id"),
                "external_id": ticker,
                "evidence": deepcopy(
                    {
                        key: row[key]
                        for key in (
                            "outcome_name",
                            "contributor_outcome_ids",
                            "observed_at",
                            "over_probability",
                            "source_mark",
                            "hit",
                            "actual",
                            "is_winner",
                            "resolution_source",
                            "player",
                            "stat",
                            "line",
                        )
                        if key in row
                    }
                ),
            }
        )
    return selected, withheld


def _typed(
    row: dict, market: Any, player_and_stat: Callable, team_forms: set
) -> tuple[dict, str | None]:
    ticker = getattr(market, "external_id", "") or ""
    protected = (
        _PROTECTED_SERIES.get(ticker.split("-", 1)[0])
        if getattr(market, "source", None) == "kalshi"
        else None
    )
    name = row.get("market_name") or ""
    # Only a verified protected series may shed the suffix for parsing.
    if protected and name.casefold().endswith(" (protected)"):
        name = name[: -len(" (protected)")]
    typed = type_prop_row(
        name,
        row.get("outcome_name"),
        player_and_stat,
        team_forms,
        additional_stats=_EXTRA_PROP_STATS,
    )
    if protected and typed.get("stat_key") != protected:
        typed = {"refused": "protected_stat_mismatch"}
    return typed, protected


def annotate_prop_fields(
    rows: list[dict],
    *,
    markets: Mapping[int, Any],
    player_and_stat: Callable,
    home_team: str | None,
    away_team: str | None,
) -> None:
    """Name the predicate on the served over axis, or retain an explicit refusal.

    This reuses the closed typed-stat vocabulary. An ambiguous predicate is
    retained unchanged, with null typed parts; it is never guessed or dropped.
    Protected labels precede all grouping so they cannot be averaged with a
    standard contract, including on finished games.
    """
    forms = _team_forms(home_team, away_team)
    for row in rows:
        typed, protected = _typed(
            row, markets.get(row.get("_market_id")), player_and_stat, forms
        )
        if "refused" in typed:
            row.update(
                player=None,
                stat=None,
                line=None,
                side=None,
                period=None,
                typing_refusal=typed["refused"],
            )
            continue
        stat = typed["stat_key"]
        label = _LABELS[stat] + (" (Protected)" if protected else "")
        count = typed["count"] + (typed["kind"] == "count_at_most")
        row.update(
            player={"key": typed["subject_key"], "name": typed["subject_label"]},
            stat={"key": stat + ("_protected" if protected else ""), "label": label},
            line={"kind": "count_at_least", "value": count, "label": f"{count}+"},
            side="over",
            period="full_game",
        )
        if protected:
            row["market_name"] = f"{away_team} vs {home_team}: {label}"


_NBA_STANDARD_SERIES = {
    "points": "KXNBAPTS",
    "rebounds": "KXNBAREB",
    "assists": "KXNBAAST",
}


def _nba_count_key(row: dict, markets: Mapping[int, Any]) -> tuple | None:
    player = row.get("player")
    stat = (row.get("stat") or {}).get("key")
    line = row.get("line") or {}
    if (
        not player
        or stat not in _NBA_STANDARD_SERIES
        or row.get("period") != "full_game"
        or line.get("kind") != "count_at_least"
        or type(line.get("value")) is not int
    ):
        return None
    source = row.get("source")
    if source == "kalshi":
        market = markets.get(row.get("_market_id"))
        ticker = getattr(market, "external_id", "") or ""
        if ticker.split("-", 1)[0] != _NBA_STANDARD_SERIES[stat]:
            return None
    elif source != "polymarket":
        return None
    return player["key"], stat, line["value"]


def _proved_over_grade(row: dict) -> bool | None:
    if (row.get("source_mark") or {}).get("state") != "settled":
        return None
    hit = row.get("hit")
    if hit is None:
        hit = row.get("is_winner")
    if not isinstance(hit, bool):
        return None
    return not hit if row.get("_inverted") else hit


def _first_reading(legs: list[dict], field: str) -> tuple[dict, float] | None:
    for leg in legs:
        reading = _probability(leg.get(field))
        if reading is not None:
            return leg, reading
    return None


def blend_nba_prop_rows(
    rows: list[dict],
    *,
    markets: Mapping[int, Any],
    sport_key: str | None,
    is_live: bool = False,
    live_movements: Mapping[int, bool] | None = None,
) -> list[dict]:
    """Fold two standard NBA books on the existing full-game count predicate.

    The Polymarket Over leg supplies its venue's number. Its Under leg is
    already oriented to Over and can supply the number when it is the only
    leg. Two markets from the same venue are ambiguous and remain untouched.
    """
    if sport_key != "basketball_nba":
        return rows
    groups: dict[tuple, list[dict]] = {}
    for row in rows:
        key = _nba_count_key(row, markets)
        if key is not None:
            groups.setdefault(key, []).append(row)

    replacements: dict[int, dict | None] = {}
    for group in groups.values():
        kalshi = [row for row in group if row["source"] == "kalshi"]
        poly = [row for row in group if row["source"] == "polymarket"]
        poly_over = [row for row in poly if not row.get("_inverted")] or poly
        if len(kalshi) != 1 or len(poly_over) != 1:
            continue
        kalshi_row, poly_row = kalshi[0], poly_over[0]
        if any(row["_market_id"] != poly_row["_market_id"] for row in poly):
            continue

        pair = (kalshi_row, poly_row)
        grades = [(leg, _proved_over_grade(leg)) for leg in pair]
        proved = [(leg, hit) for leg, hit in grades if hit is not None]
        if len(proved) == 2 and proved[0][1] != proved[1][1]:
            continue
        source_mark = fold_prop_source_marks(leg.get("source_mark") for leg in pair)
        if not proved and source_mark["state"] != "blend":
            continue

        current = pair
        if is_live and not proved:
            current = recent_live_prop_readings(*pair, movements=live_movements)
            if not current:
                for leg in group:
                    replacements[id(leg)] = None
                continue
            if len(current) == 1:
                source_mark = fold_prop_source_marks(leg.get("source_mark") for leg in current)

        row = dict(kalshi_row)
        if len(current) == 1:
            row.update(source=current[0]["source"], _market_id=current[0]["_market_id"])
        row["_untradeable_live_player_book"] = all(
            bool(leg.get("_untradeable_live_player_book")) for leg in current
        )
        row["_verified_live_player_fallback"] = any(
            bool(leg.get("_verified_live_player_fallback")) for leg in current
        )
        books = (
            [kalshi_row],
            [poly_row, *(leg for leg in poly if leg is not poly_row)],
        )
        pregame = [
            reading
            for book in books
            if (reading := _first_reading(book, "pregame_mark")) is not None
        ]
        opening = [
            reading
            for book in books
            if (reading := _first_reading(book, "opening_over_probability")) is not None
        ]
        row["pregame_mark"] = (
            blend_mean(value for _, value in pregame) if pregame else None
        )
        row["opening_over_probability"] = (
            blend_mean(value for _, value in opening) if opening else None
        )
        bases = {leg.get("pregame_mark_source") for leg, _ in pregame}
        row["pregame_mark_source"] = next(iter(bases)) if len(bases) == 1 else None
        row["pregame_source_mark"] = (
            quote_source_mark(
                {"key": leg["source"], "probability": value} for leg, value in pregame
            )
            if pregame
            else no_source_mark("no_probability")
        )
        row["all_sources"] = [leg["source"] for leg in current]
        row["source_count"] = len(current)
        row["_market_ids"] = sorted({leg["_market_id"] for leg in pair})
        row["contributor_outcome_ids"] = sorted(
            {
                outcome_id
                for leg in current
                for outcome_id in leg.get("contributor_outcome_ids", [])
            }
        )
        row["observed_at_by_source"] = {
            leg["source"]: leg["observed_at"] for leg in current if leg.get("observed_at")
        }
        row["observed_at"] = blended_observed_at(leg.get("observed_at") for leg in current)

        if proved:
            graded, hit = proved[0]
            evidence = graded["source_mark"]["settled"]
            row.update(
                hit=hit,
                is_winner=hit,
                actual=graded.get("actual"),
                resolution_source=graded.get("resolution_source"),
                _market_id=graded["_market_id"],
                over_probability=graded["over_probability"],
                source_mark=settled_source_mark(
                    evidence.get("source"), "Won" if hit else "Lost", evidence.get("at")
                ),
                movement=None,
            )
        else:
            row["over_probability"] = blend_mean(
                leg["over_probability"] for leg in current
            )
            row["source_mark"] = source_mark
            row["movement"] = (
                round(row["over_probability"] - row["opening_over_probability"], 4)
                if len(opening) == len(pair) == len(current)
                else None
            )

        replacements.update((id(leg), None) for leg in group)
        replacements[id(kalshi_row)] = row

    result = []
    for row in rows:
        selected = replacements.get(id(row), row)
        if selected is not None:
            result.append(selected)
    return result


def _book_width(row: dict, legs: Mapping[int, Any]) -> float:
    widths = []
    for oid in row.get("contributor_outcome_ids", []):
        leg = legs.get(oid)
        bid = _probability(getattr(leg, "current_yes_bid", None))
        ask = _probability(getattr(leg, "current_yes_ask", None))
        if bid is None or ask is None or ask == 0 or bid > ask:
            return float("inf")
        widths.append(ask - bid)
    return round(max(widths), 10) if widths else float("inf")


def _shape_entry(
    row: dict,
    typed: dict,
    protected: bool,
    entries: list[tuple[dict, dict, bool]],
    home_team: str | None,
    away_team: str | None,
) -> dict:
    """The same names and over-axis prices before and after settlement."""
    result = dict(row)
    stat = typed["stat_key"]
    count = typed["count"] + (typed["kind"] == "count_at_most")
    label = _LABELS[stat] + (" (Protected)" if protected else "")
    result.update(
        player={"key": typed["subject_key"], "name": typed["subject_label"]},
        stat={"key": stat + ("_protected" if protected else ""), "label": label},
        line={"kind": "count_at_least", "value": count, "label": f"{count}+"},
        side="over",
        period="full_game",
        contract_key="kalshi_protected" if protected else str(row.get("source")),
        market_name=f"{away_team} vs {home_team}: {label}",
        outcome_name=f"{typed['subject_label']}: {count}+",
        threshold=count,
        represented_outcome_ids=sorted(
            {
                oid
                for entry in entries
                for oid in entry[0].get("contributor_outcome_ids", [])
            }
        ),
        _inverted=False,
        all_sources=[row["source"]],
        source_count=1,
    )
    if typed["side"] == "under" and isinstance(result.get("movement"), (int, float)):
        result["movement"] = -result["movement"]
    # Installed SourceLabels shows no pill for this compatibility key. Actual
    # venue provenance stays in the mark, including for a finished card.
    if row.get("source") == "polymarket":
        result["source"] = "bainluck"
    return result


def shape_nfl_prop_rows(
    rows: list[dict],
    *,
    markets: Mapping[int, Any],
    legs: Mapping[int, Any],
    player_and_stat: Callable,
    home_team: str | None,
    away_team: str | None,
    sport_key: str | None,
    orient_under_verdict: Callable[[dict], dict],
) -> tuple[list[dict], list[dict]]:
    """One standard row per typed prop; protected remains a separate family.

    The hold records name every discarded contributor. A source-only prop
    remains present, including Polymarket rows older apps couldn't parse.
    Untyped rows are left intact. A graded pair uses the existing Kalshi-first
    preference, never a price or verdict average. Both verdicts stay in holds.
    A graded Polymarket book uses its Over leg (or reorients its lone Under),
    retaining both leg identities and the existing grade without re-grading.
    """
    if sport_key != "americanfootball_nfl":
        return rows, []
    team_forms = _team_forms(home_team, away_team)
    groups: dict[tuple, list[tuple[dict, dict, bool]]] = {}
    untouched = []
    for row in rows:
        market = markets.get(row.get("_market_id"))
        typed, protected_stat = _typed(row, market, player_and_stat, team_forms)
        if "refused" in typed or typed["stat_key"] not in _LABELS:
            untouched.append(row)
            continue
        if protected_stat is not None and protected_stat != typed["stat_key"]:
            untouched.append(row)
            continue
        # Installed readers group by the full market name. Name the family
        # before the grade/live split so one ladder cannot split in mid-game.
        label = _LABELS[typed["stat_key"]] + (" (Protected)" if protected_stat else "")
        row = {**row, "market_name": f"{away_team} vs {home_team}: {label}"}
        count = typed["count"] + (typed["kind"] == "count_at_most")
        key = (typed["subject_key"], typed["stat_key"], count, bool(protected_stat))
        entry = (row, typed, bool(protected_stat))
        groups.setdefault(key, []).append(entry)

    selected = []
    held = []
    for (player, stat, count, protected), entries in groups.items():
        # First choose one own-side leg per venue/market. A genuine over/yes
        # leg outranks the complemented under leg of that SAME book.
        books: dict[tuple, tuple[dict, dict, bool]] = {}
        book_entries: dict[tuple, list[tuple[dict, dict, bool]]] = {}
        for entry in entries:
            row, typed, _ = entry
            key = (row.get("source"), row.get("_market_id"))
            book_entries.setdefault(key, []).append(entry)
            previous = books.get(key)
            if previous is None or (
                typed["side"] == "over" and previous[1]["side"] != "over"
            ):
                books[key] = entry
        has_grade = any(
            e[0].get("resolution_source") is not None or e[0].get("hit") is not None
            for e in entries
        )
        shaped_books = {}
        for key, (row, typed, _) in books.items():
            own_entries = book_entries[key]
            result = _shape_entry(
                row, typed, protected, own_entries, home_team, away_team
            )
            if typed["side"] == "under" and any(
                e[0].get("resolution_source") is not None or e[0].get("hit") is not None
                for e in own_entries
            ):
                # Reorient this book's verdict once. The existing route gate
                # preserves void/retraction refusals; no result is inferred.
                result.update(orient_under_verdict(row))
                if row.get("hit") is not None:
                    result["hit"] = not row["hit"]
                elif row.get("source_mark", {}).get("state") == "settled":
                    won = result.get("is_winner")
                    result["source_mark"] = (
                        {
                            **row["source_mark"],
                            "settled": {
                                **row["source_mark"]["settled"],
                                "result": "Won" if won else "Lost",
                            },
                        }
                        if won is not None
                        else no_source_mark("settled_verdict_unproved")
                    )
            shaped_books[key] = result
        # No book width after settlement. Preserve the existing Kalshi-first
        # tie-break even if only one venue has graded, keeping one rung in
        # every state. The hold below retains each venue's own verdict.
        chosen = min(
            books.values(),
            key=lambda e: (
                0 if has_grade else _book_width(e[0], legs),
                e[0].get("source") != "kalshi",
                e[0].get("_market_id") or 0,
            ),
        )
        row, typed, _ = chosen
        result = dict(shaped_books[(row.get("source"), row.get("_market_id"))])
        result["represented_outcome_ids"] = sorted(
            {oid for e in entries for oid in e[0].get("contributor_outcome_ids", [])}
        )
        selected.append(result)

        venues = {entry[0].get("source") for entry in entries}
        if len(venues) > 1:
            width = _book_width(row, legs)
            known_widths = [
                _book_width(entry[0], legs)
                for entry in books.values()
                if _book_width(entry[0], legs) != float("inf")
            ]
            selection = "book_width_unknown"
            if has_grade:
                selection = "settled_source_preference"
            elif len(known_widths) == 1:
                selection = "only_known_book"
            elif known_widths:
                selection = (
                    "book_width_tie"
                    if known_widths.count(width) > 1
                    else "tighter_book"
                )
            held.append(
                {
                    "player": player,
                    "stat": stat,
                    "at_least": count,
                    "reason": (
                        "participation_rule_differs"
                        if stat in _VERIFIED_PARTICIPATION_HOLDS
                        else "contract_equivalence_unverified"
                    ),
                    "selected_source": row.get("source"),
                    "selection": selection,
                    "selected_outcome_ids": list(
                        row.get("contributor_outcome_ids", [])
                    ),
                    "candidate_outcome_ids": sorted(
                        {
                            oid
                            for e in entries
                            for oid in e[0].get("contributor_outcome_ids", [])
                        }
                    ),
                    "candidate_market_ids": sorted(
                        {e[0]["_market_id"] for e in entries}
                    ),
                    **(
                        {
                            "candidate_verdicts": [
                                {
                                    "source": source,
                                    "market_id": market_id,
                                    "represented_outcome_ids": candidate[
                                        "represented_outcome_ids"
                                    ],
                                    "hit": candidate.get("hit"),
                                    "is_winner": candidate.get("is_winner"),
                                    "resolution_source": candidate.get(
                                        "resolution_source"
                                    ),
                                    "settled": candidate.get("source_mark", {}).get(
                                        "settled"
                                    ),
                                }
                                for (source, market_id), candidate in sorted(
                                    shaped_books.items()
                                )
                            ]
                        }
                        if has_grade
                        else {}
                    ),
                }
            )
    return untouched + selected, held

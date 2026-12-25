"""Compare complete Kalshi fields without treating separate events as a ladder."""

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from itertools import combinations
from typing import Literal, NamedTuple

from app.utils.discover_comparison_inputs import Record, instant
from app.utils.discover_kalshi_ranks import MIN_ROWS, _index
from app.utils.discover_milestones import Board, _eligible, _field_rows, _tables


class Column(NamedTuple):
    ticker: str
    question: str
    label: str
    settlement_month: int


class Series(NamedTuple):
    section: str
    title: str
    subject: str
    category: str
    stop_month: int
    columns: tuple[Column, ...]
    timing: Literal["simultaneous", "tournament", "qualification", "new_year"] = (
        "simultaneous"
    )
    fixed_year: int | None = None
    nested: bool = False


# YY is the year of the event, not necessarily when the markets settle.
# Stop before the first result could be known. Never pair by sport alone.
_SERIES = (
    Series(
        "Season honors",
        "NBA awards",
        "Player",
        "championship",
        4,
        (
            Column("NBAAWARDFIN-YYMVP", "MVP Finalists", "MVP finalist", 7),
            Column(
                "NBA1STTEAM-YY",
                "All-Pro Basketball First Team Selections",
                "All-NBA first team",
                7,
            ),
        ),
    ),
    Series(
        "Rookie honors",
        "NBA rookie awards",
        "Player",
        "championship",
        4,
        (
            Column(
                "NBAAWARDFIN-YYROY",
                "Rookie of the Year Finalists",
                "Rookie of the Year finalist",
                7,
            ),
            Column(
                "NBAROOKIE1STTEAM-YY",
                "All-Rookie First Team Selections",
                "All-Rookie first team",
                7,
            ),
        ),
    ),
    Series(
        "Postseason",
        "Big East men’s basketball",
        "Team",
        "championship",
        3,
        (
            Column(
                "NCAAMBCONF1SEED-YYBIGEAST",
                "Big East Conference Tournament: #1 Seed",
                "No. 1 seed",
                3,
            ),
            Column(
                "NCAAMBBIGEASTQUAL-YY",
                "College Basketball Men's Big East Championship Game Qualifiers",
                "Reach final",
                3,
            ),
        ),
        timing="tournament",
    ),
    Series(
        "League phase",
        "Champions League qualification",
        "Club",
        "championship",
        1,
        (
            Column(
                "UCLROUND-YYRO16",
                "Champions League Round of 16 Qualifiers",
                "Last 16",
                3,
            ),
            Column("UCLTOP8-YY", "League Phase Top 8 Finishers", "Top 8", 1),
        ),
        timing="qualification",
        nested=True,
    ),
    Series(
        "Weather",
        "New Year’s Eve",
        "City",
        "weather",
        12,
        (
            Column(
                "SNOWNYE-31DECYY", "Where will it snow on New Year's Eve?", "Snow", 1
            ),
            Column(
                "RAINNYE-31DECYY", "Where will it rain on New Year's Eve?", "Rain", 1
            ),
        ),
        timing="new_year",
    ),
    Series(
        "Assignments",
        "US Senate committees",
        "Committee",
        "politics",
        1,
        tuple(
            Column(
                f"{code}COMMITTEE-27",
                f"Which Senate committees will {name} be assigned to?",
                name,
                3,
            )
            for code, name in (
                ("ANDREWS", "Annie Andrews"),
                ("COOPER", "Roy Cooper"),
                ("ELSAYED", "Abdul El-Sayed"),
                ("TALARICO", "James Talarico"),
            )
        ),
        fixed_year=2027,
    ),
)
FIELD_PATTERN = (
    "^KX("
    + "|".join(
        col.ticker.replace("YY", "[0-9]{2}") for s in _SERIES for col in s.columns
    )
    + ")$"
)


def _settlements(series, year, columns, ends):
    # The two national weather fields may close hours apart on January 1.
    if series.timing == "new_year":
        return all((d.year, d.month, d.day) == (year + 1, 1, 1) for d in ends) and abs(
            ends[0] - ends[1]
        ) <= timedelta(hours=3)
    if any(
        (end.year, end.month) != (year, c.settlement_month)
        for c, end in zip(columns, ends, strict=True)
    ):
        return False
    if series.timing == "tournament":
        return timedelta(0) < ends[1] - ends[0] <= timedelta(days=7)
    if series.timing == "qualification":
        return ends[1] < ends[0]
    return len(set(ends)) == 1


def _candidates(series, group, cutoff, now):
    year = cutoff.year
    # At most three people on a phone. Compare the same set of committee
    # names across all three, never fill a gap from a fourth person's book.
    for columns in combinations(series.columns, min(3, len(series.columns))):
        tickers = ["KX" + c.ticker.replace("YY", str(year)[2:]) for c in columns]
        if not all(
            t in group and group[t]["name"] == col.question
            for t, col in zip(tickers, columns, strict=True)
        ):
            continue
        parents = [group[t] for t in tickers]
        ends = [instant(m["resolution_date"]) for m in parents]
        if not all(ends) or not _settlements(series, year, columns, ends):
            continue
        pools = _index(group, tickers, now)
        if not pools:
            continue
        # A league-phase top-eight finish implies qualification for the
        # last 16. An award finalist need not make the first team.
        relation = "nested" if series.nested else "separate"
        rows = _field_rows(pools, now, relation=relation)
        board = Board(
            series.section,
            f"{series.title} · {year}",
            series.subject,
            tuple(c.label for c in columns),
            cutoff,
        )
        yield board, parents, rows, [p.values() for p in pools]


def _groups(items, now):
    scopes = defaultdict(dict)
    for scope, m in items:
        if m.get("market_type") == "field":
            scopes[scope][m["external_id"]] = m
    for series in _SERIES:
        for year in (now.year, now.year + 1):
            if year >= 2100 or series.fixed_year not in (None, year):
                continue
            day = 30 if series.timing == "new_year" else 1
            cutoff = datetime(year, series.stop_month, day, tzinfo=UTC)
            if cutoff <= now:
                continue
            candidates = (
                option
                for scope, group in scopes.items()
                if scope.category == series.category
                for option in _candidates(series, group, cutoff, now)
            )
            # Most complete rows before display truncation, ties in spec order.
            best = max(candidates, key=lambda choice: len(choice[2]), default=None)
            if best and len(best[2]) >= MIN_ROWS:
                yield best
                break


def build_field_comparisons(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    """Choose the nearest complete edition in each series."""
    now = instant(as_of)
    if not now:
        raise ValueError("as_of must include a time zone")
    return _tables(_groups(_eligible(rows, now, FIELD_PATTERN), now))

"""Direct Kalshi comparisons. Each table uses either one parent per column
(rounds, selections and player targets) or one per row (counts). No estimates.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import NamedTuple

from app.utils.discover_comparison_inputs import (
    Record,
    identifier,
    instant,
    key,
    markets,
    probability,
    text,
)
from app.utils.discover_kalshi_ranks import MAX_AGE, MIN_ROWS, _book, _index


class Board(NamedTuple):
    section: str
    title: str
    subject: str
    columns: tuple[str, ...]
    cutoff: datetime


# The suffix, full question and settlement month must all agree. Different
# rounds can settle separately. The season is bound by the event ticker.
# The fourth value is a conservative stop month, before selection or the
# deciding games. Never keep a table up until a lagging settlement date.
# For example, both All-Star selections concern the same game even though
# the selection market settles in July and the starter market in March.
_FIELDS = (
    (
        "Playoffs",
        "Champions League",
        "Club",
        3,
        (
            (
                "UCLROUND-YYQUAR",
                "Champions League Quarterfinals Qualifiers",
                3,
                "Quarters",
            ),
            ("UCLROUND-YYSEMI", "Champions League Semifinals Qualifiers", 4, "Semis"),
            ("UCLROUND-YYFINAL", "Champions League Final Qualifiers", 5, "Final"),
        ),
    ),
    (
        "Tournament",
        "Men’s college basketball",
        "Team",
        3,
        (
            ("MARMADROUND-YYR76", "Men's Round of 76 Qualifiers", 3, "Round of 76"),
            ("MARMADROUND-YYR64", "Men's Round of 64 Qualifiers", 3, "Round of 64"),
        ),
    ),
    (
        "Playoffs",
        "WNBA postseason",
        "Team",
        8,
        (
            (
                "WNBAPLAYOFF-YY",
                "Women's Pro Basketball Playoff Qualifiers",
                12,
                "Playoffs",
            ),
            (
                "WNBASEMIFINAL-YY",
                "Women's Pro Basketball Semifinals Qualifiers",
                12,
                "Semis",
            ),
            ("WNBAFINAL-YY", "Women's Pro Basketball Finals Qualifiers", 12, "Finals"),
        ),
    ),
    (
        "Selections",
        "NBA All-Star Game",
        "Player",
        1,
        (
            ("NBAALLSTARS-YY", "Pro Basketball All-Star Selections", 7, "All-Star"),
            (
                "NBAASSTARTERS-YY",
                "Pro Basketball All-Star Game Starter Selections",
                3,
                "Starter",
            ),
        ),
    ),
    (
        "Season goals",
        "NHL player goals",
        "Player",
        4,
        tuple(
            (f"NHLSEASONGOALS-YYC{n}", f"NHL: {n}+ Goals Season", 4, f"{n}+")
            for n in (40, 50)
        ),
    ),
    (
        "Season points",
        "NHL player points",
        "Player",
        4,
        tuple(
            (f"NHLSEASONPPTS-YYC{n}", f"NHL: {n}+ Points Season", 4, f"{n}+")
            for n in (90, 100, 110)
        ),
    ),
    (
        "First round",
        "French presidential election",
        "Department",
        3,
        tuple(
            (
                f"FRPRES1RDEPTS-YY{code}-1",
                f"French presidential first round: which departments will {name} win?",
                4,
                name,
            )
            for code, name in (
                ("MLEP", "Le Pen"),
                ("JMEL", "Mélenchon"),
                ("DLIS", "Lisnard"),
            )
        ),
    ),
)
_AWARDS = {
    "KXGRAMMYCOUNT": ("Grammy", "Artist"),
    "KXCCCOUNT": ("Critics Choice", "Film"),
}
_HOSTS = {
    "SAS": "San Antonio",
    "PHI": "Philadelphia",
    "OKC": "Oklahoma City",
    "NYK": "New York",
    "MIA": "Miami",
    "LAL": "Los Angeles L",
    "BOS": "Boston",
}
_FIELD_TICKERS = [
    code.replace("YY", "[0-9]{2}") for *_, cols in _FIELDS for code, *_ in cols
]
MILESTONE_PATTERN = (
    r"^KX("
    + "|".join(_FIELD_TICKERS)
    + r"|(GRAMMYCOUNT|CCCOUNT|NBAPLAYOFFHOST)-[A-Z0-9]+)$"
)


def _ordered(legs):
    return all(
        a[k] >= b[k]
        for a, b in pairwise(legs)
        for k in ("current_probability", "current_yes_bid", "current_yes_ask")
    )


def _field_rows(pools, now, *, relation):
    """Every column needs the same contender. Only nested events imply an order."""
    if relation not in ("nested", "exclusive", "separate"):
        raise ValueError("Unknown field relation")
    rows = []
    for code in set.intersection(*(set(p) for p in pools)):
        legs = [p[code] for p in pools]
        name = legs[0]["name"]
        if key(name) in {
            "other",
            "others",
            "any other",
            "field",
            "the field",
            "none",
            "yes",
            "no",
            "someone else",
            "anyone else",
            "none of the above",
        }:
            continue
        if any(
            any(k in o for o in legs)
            and (not legs[0].get(k) or any(o.get(k) != legs[0][k] for o in legs))
            for k in ("name", "entity_id", "subject_id", "artist")
        ):
            continue
        if not all(_book(o, now) for o in legs):
            continue
        if relation == "exclusive":
            if sum(o["current_probability"] for o in legs) > 1 + 1e-12:
                continue
        elif relation == "nested" and not _ordered(legs):
            continue
        rows.append((text(name), legs, None))
    return rows


def _fields(items, now):
    for section, title, subject, month, columns in _FIELDS:
        election = subject == "Department"
        for year in (now.year, now.year + 1):
            cutoff = datetime(year, month, 1, tzinfo=UTC)
            if cutoff <= now or year >= 2100:
                continue
            codes = ["KX" + code.replace("YY", str(year)[2:]) for code, *_ in columns]
            candidates = defaultdict(dict)
            for scope, m in items:
                if (
                    scope.category != ("politics" if election else "championship")
                    or m.get("market_type") != "field"
                ):
                    continue
                code = m["external_id"]
                if code in codes:
                    candidates[scope][code] = m
            for group in candidates.values():
                if len(group) != len(columns):
                    continue
                parents = [group[code] for code in codes]
                ends = [instant(m["resolution_date"]) for m in parents]
                if any(
                    text(m["name"]) != name
                    or (end.year, end.month) != (year + int(election), settle)
                    for m, end, (_, name, settle, _) in zip(
                        parents, ends, columns, strict=True
                    )
                ):
                    continue
                if section == "Tournament":
                    if not timedelta(0) < ends[1] - ends[0] <= timedelta(days=7):
                        continue
                elif len({col[2] for col in columns}) == 1 and len(set(ends)) != 1:
                    continue
                pools = _index(group, codes, now)
                if not pools:
                    continue
                rows = _field_rows(
                    pools, now, relation="exclusive" if election else "nested"
                )
                period = (
                    str(year)
                    if not section.startswith("Season")
                    else f"{year-1}–{str(year)[2:]}"
                )
                spec = Board(
                    section,
                    f"{title} · {period}",
                    subject,
                    tuple(c[3] for c in columns),
                    cutoff,
                )
                yield spec, parents, rows, [p.values() for p in pools]


def _count_spec(m, scope):
    ticker = m["external_id"]
    end = instant(m["resolution_date"])
    if match := re.fullmatch(r"KXNBAPLAYOFFHOST-([0-9]{2})([A-Z]{2,3})", ticker):
        name = _HOSTS.get(match[2])
        year = 2000 + int(match[1])
        if (
            not name
            or scope.category != "championship"
            or m.get("market_type") != "field"
            or (end.year, end.month) != (year, 7)
            or text(m["name"]) != f"{name}: Number of Home Playoff Games"
        ):
            return None
        return Board(
            "Playoffs",
            f"NBA home playoff games · {year}",
            "Team",
            ("4+", "6+", "8+"),
            datetime(year, 4, 1, tzinfo=UTC),
        ), ("LA Lakers" if match[2] == "LAL" else name)
    if scope.category != "entertainment" or m.get("market_type") != "quantity":
        return None
    match = re.fullmatch(
        r"(KXGRAMMYCOUNT|KXCCCOUNT)-([0-9]{2})([A-Z]{3})([0-9]{2})[A-Z0-9]+", ticker
    )
    if not match:
        return None
    try:
        month = (
            "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split().index(match[3])
            + 1
        )
        day = datetime(2000 + int(match[4]), month, int(match[2]), tzinfo=UTC)
    except ValueError:
        return None
    label, noun = _AWARDS[match[1]]
    title = re.fullmatch(
        r"How many awards will (.+) win at the ([1-9][0-9]{0,2}(?:st|nd|rd|th)) "
        + label
        + r" Awards\?",
        text(m["name"]),
    )
    if (
        not title
        or not day <= end <= day + timedelta(days=14)
        or key(title[1]) in {"other", "yes", "no", "none"}
    ):
        return None
    return (
        Board(
            "Award wins",
            f"{title[2]} {label} Awards · {day.year}",
            noun,
            ("2+", "3+", "4+"),
            day,
        ),
        title[1],
    )


def _valid_rung(leg):
    if probability(leg) is not None:
        return True
    # A one-sided tail with a zero bid or no offers has no midpoint.
    bid, ask = leg.get("current_yes_bid"), leg.get("current_yes_ask")
    return (
        leg.get("current_probability") is None
        and type(bid) in (float, int)
        and type(ask) in (float, int)
        and 0 <= bid <= ask <= 1
        and (bid == 0 or ask == 1)
    )


def _counts(items, now):
    groups = defaultdict(list)
    for scope, m in items:
        if spec := _count_spec(m, scope):
            board, name = spec
            if board.cutoff > now and board.cutoff.year <= now.year + 1:
                groups[scope, board, instant(m["resolution_date"])].append((name, m))
    for (_, board, _), group in groups.items():
        names = Counter(key(n) for n, _ in group)
        subjects = Counter(str(m.get("subject_id")) for _, m in group)
        rows = []
        for name, m in group:
            if names[key(name)] != 1 or (
                "subject_id" in m
                and (not m["subject_id"] or subjects[str(m["subject_id"])] != 1)
            ):
                continue
            if not (indexed := _index([m], [0], now)):
                continue
            pool = indexed[0]
            host = board.subject == "Team"
            lines = range(2, 15, 2) if host else range(1, len(pool) + 1)
            if set(pool) != {str(n) for n in lines}:
                continue
            # Even unshown tails must be correctly labelled and coherent.
            # An empty one-sided tail has no probability to compare.
            if any(
                o["name"] != (f"{n}+ home playoff games" if host else f"At least {n}")
                or not _valid_rung(o)
                for n, o in pool.items()
            ):
                continue
            ladder = [pool[str(n)] for n in lines]
            if any(
                a < b
                for k in ("current_probability", "current_yes_bid", "current_yes_ask")
                for a, b in pairwise([o[k] for o in ladder if o.get(k) is not None])
            ):
                continue
            legs = [pool.get(col[:-1]) for col in board.columns]
            if all(o and _book(o, now) for o in legs):
                rows.append((name, legs, m))
        fields = [
            [
                o
                for _, m in group
                for o in m["outcomes"]
                if o.get("external_id") == m["external_id"] + "-" + label[:-1]
            ]
            for label in board.columns
        ]
        yield board, [], rows, fields


def _field_highs(entries, fields):
    # A better quote on an omitted or one-sided row must not promote
    # the next contender. Never send that unusable price as a highlight.
    highs = []
    for i, field in enumerate(fields):
        best = max(legs[i]["current_probability"] for _, legs, _ in entries)
        hidden = any(
            o.get("current_probability") is not None
            and (probability(o) is None or o["current_probability"] > best)
            for o in field
        )
        highs.append(None if hidden else best)
    return highs


def _eligible(rows, now, pattern):
    inputs = [
        (scope, m)
        for m, _, scope in markets(rows, now)
        if scope.source == "kalshi"
        and m.get("mutually_exclusive") is False
        and text(m.get("name"))
        and text(m.get("external_id"))
        and text(m["external_id"]) == m["external_id"]
        and re.match(pattern, m["external_id"])
    ]
    tickers = Counter(m["external_id"] for _, m in inputs)
    outcomes = Counter(identifier(o) for _, m in inputs for o in m["outcomes"])
    return [
        (scope, m)
        for scope, m in inputs
        if tickers[m["external_id"]] == 1
        and all(outcomes[identifier(o)] == 1 for o in m["outcomes"])
    ]


def _tables(groups):
    choices = {}
    for board, parents, entries, fields in groups:
        if len(entries) < MIN_ROWS:
            continue
        entries.sort(
            key=lambda r: ([-o["current_probability"] for o in r[1]], key(r[0]))
        )
        entries = entries[:6]
        by_subject = not parents
        if by_subject:
            parents = [m for _, _, m in entries]
        cells = [o for _, legs, _ in entries for o in legs]
        oldest = min(instant(o["last_updated"]) for o in cells)
        expires = min(
            [board.cutoff, oldest + MAX_AGE]
            + [
                instant(m[k])
                for m in parents + cells
                for k in (
                    "resolution_date",
                    "expiration_time",
                    "window_end",
                    "expires_at",
                    "close_time",
                )
                if m.get(k)
            ]
        )
        card = dict(
            kind="milestones",
            source="kalshi",
            section=board.section,
            title=board.title,
            subject=board.subject,
            columns=list(board.columns),
            by_subject=by_subject,
            field_highs=_field_highs(entries, fields),
            market_ids=[identifier(m) for m in parents],
            rows=[
                dict(
                    name=name,
                    outcome_ids=[identifier(o) for o in legs],
                    probabilities=[o["current_probability"] for o in legs],
                )
                for name, legs, _ in entries
            ],
            oldest_quote=oldest.isoformat(),
            expires_at=expires.isoformat(),
        )
        # Avoid repeated season/cohort tables even with multiple scopes.
        topic = (board.section, board.subject, board.columns)
        priority = (board.cutoff, -len(entries), card["market_ids"])
        if topic not in choices or priority < choices[topic][0]:
            choices[topic] = priority, card
    return sorted(
        (c for _, c in choices.values()),
        key=lambda c: (c["expires_at"], c["title"], c["market_ids"]),
    )


def build_milestones(rows: Iterable[Record], *, as_of: datetime) -> list[dict]:
    """One complete direct table per topic. A stale cell removes the whole row."""
    now = instant(as_of)
    if not now:
        raise ValueError("as_of must include a time zone")
    items = _eligible(rows, now, MILESTONE_PATTERN)
    return _tables([*_fields(items, now), *_counts(items, now)])

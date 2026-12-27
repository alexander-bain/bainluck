"""Fact checks for a title and a request, with no reference to the system clock."""

from __future__ import annotations
from dataclasses import replace
from decimal import Decimal

import re

from .scope import Calendar, Scope, fold, numerals, parse

# Measured units are deliberately a closed set. Unknown words remain visible.
UNIT_WORDS = {
    "yard": "yard yards yd yds",
    "point": "point points pt pts",
    "inch": "inches inch",
    "foot": "feet foot ft",
    "dollar": "bucks buck dollar dollars usd",
    "touchdown": "touchdowns touchdown td tds",
    "vote": "votes vote",
    "case": "cases case",
    "goal": "goal goals",
    "win": "win wins",
    "seat": "seat seats",
    "mile": "miles mile",
    "share": "share shares",
    "pound": "pound pounds lb lbs",
    "run": "runs run",
    "degree": "degree degrees",
    "second": "second seconds secs sec",
    "hour": "hour hours hrs hr",
    "percent": "pct percent",
    "day": "days day",
    "week": "weeks week",
    "month": "months month",
    "person": "persons people person",
    "year": "years year",
}
UNITS = {v: k for k, values in UNIT_WORDS.items() for v in values.split()}
UNIT = "|".join(sorted(UNITS, key=len, reverse=True))
ORDINAL = "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split()


def roman(v):
    # Ordinals written as Roman numerals after an edition-bearing noun.
    table = [
        (100, "c"),
        (90, "xc"),
        (50, "l"),
        (40, "xl"),
        (10, "x"),
        (9, "ix"),
        (5, "v"),
        (4, "iv"),
        (1, "i"),
    ]
    out = ""
    for n, c in table:
        q, v = divmod(v, n)
        out += c * q
    return out


ROMAN = {roman(n): str(n) for n in range(1, 200)}


# Numbers inside a series name identify the series. Padded identifiers keep
# all their digits. They can never supply or cancel a measurement.
_SERIES = re.compile(
    r"(?<!\w)([a-z]\s*&\s*[a-z]|[a-z]{2,15}[ -]index)\s*[- ]\s*(\d{2,4})(?![\w.%+,])"
)
_PADDED = re.compile(r"(?<![\w.$£€№,/:+-])0\d{2,}(?![\w.%+,/:])")


def separate_ids(s):
    s = _SERIES.sub(lambda m: m[1] + " seriesid" + m[2], s)
    return _PADDED.sub(lambda m: "idcode" + m[0], s)


def end_boundary(d):
    if not d.year or d.edge or d.quarter:
        return None
    if d.mode == "by" and (d.month, d.day) == (12, 31):
        return d.year + 1
    if d.mode == "before" and (d.month, d.day) in {(0, 0), (1, 1)}:
        return d.year
    return None


YEAR = r"(?:19|20)\d{2}"


def plain_language(s):
    # Split seasons end in the following calendar year. Do not create an
    # additional quantity or conjunction, or reinterpret an arbitrary range.
    def season(m):
        y = int(m[1])
        suffix = m[2]
        return str(y) + " season" if str(y + 1).endswith(suffix) else m[0]

    s = re.sub(rf"\b({YEAR})[-/–](\d{{2}}|{YEAR})\b(?![-/]\d)", season, s)
    s = re.sub(r"\bseason season\b", "season", s)
    s = re.sub(r"\b(under|over|below|above)-(?=\d)", r"\1 ", s)
    s = re.sub(
        r"\b(?:year[ -]end|the close of the year) (\d{4})\b", r"december 31 \1", s
    )
    s = re.sub(r"\b(\d{4}) (?:year[ -]?end|end)\b", r"december 31 \1", s)
    s = re.sub(r"\b(?:year|season) of (\d{4})\b", r"\1", s)
    # Preserve the relation after a counted noun, keeping strict/inclusive separate.
    s = re.sub(
        r"\b(\d+(?:\.\d+)?) ([a-z]+) or (more|fewer|less|higher|lower)\b",
        lambda m: ("at least " if m[3] in {"more", "higher"} else "at most ")
        + m[1]
        + " "
        + m[2],
        s,
    )
    s = re.sub(r"\b(\d+(?:\.\d+)?)\s*plus\b", r"at least \1", s)
    s = re.sub(r"\b(\d+)\s*(?:per cent|pct)\b", r"\1 percent", s)
    s = re.sub(r"\b(\d+) (degrees?) ([fc])\b", r"\1°\3", s)
    s = re.sub(r"(?<=[a-z])['’](?=[a-z]\w+\b)", "", s)
    # Normalize signed numbers and relation nouns without inferring a currency,
    # location, participant, profession or domain.
    s = re.sub(
        r"\b([1-9]\d*)\s*(?:or higher|or greater|and above)\b", r"at least \1", s
    )
    s = re.sub(r"\b([1-9]\d*)\s*(?:or lower|or smaller|and below)\b", r"at most \1", s)
    s = re.sub(
        r"\b([1-9]\d*)\s*(?:million|billion|trillion)\s+us dollars?\b",
        lambda m: m[0].replace("us dollars", "dollars").replace("us dollar", "dollar"),
        s,
    )
    s = re.sub(r"\b(\d+)(?:st|nd|rd|th)\s+place\b", r"rank \1", s)
    s = re.sub(r"(?:\bno\.?\s*|#)(?=\d+\b)", "rank ", s)
    s = re.sub(r"\b(\d+)\s*[- ]\s*to\s*[- ]\s*(\d+)\b", r"\1 to \2", s)
    s = re.sub(
        r"\b(?:fy|cy) ?(20\d\d)\b",
        lambda m: ("fiscal " if m[0].startswith("f") else "calendar ") + m[1],
        s,
    )
    s = re.sub(
        r"\b(?:before|prior to) (?:the )?(?:start|beginning) of (20\d\d)\b",
        r"before \1",
        s,
    )
    s = re.sub(r"\b(\d+)\s*[x×]\s*\b", r"\1 times ", s)
    s = re.sub(r"\b(?:eoy|end-of-year)\b", "end of year", s)
    s = re.sub(r"\b(?:for|in|during) the (?:year|month) of\b", "in", s)
    s = re.sub(
        r"\b(?:a|one) (?:calendar )?(day|week|month|year)\s+total\b", r"total 1 \1", s
    )
    s = re.sub(
        r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth) (?:position|place)\b",
        lambda m: "rank "
        + str(
            1
            + "first second third fourth fifth sixth seventh eighth ninth tenth".split().index(
                m[0].split()[0]
            )
        ),
        s,
    )

    # An interrogative slot is unknown. It does not name a participant.
    s = re.sub(
        r"^(?:which|what) (?:actor|actress|person|player|athlete|team|company|artist|film|country|nation|candidate|organization) (?=(?:will |would |can |could |did |is |was ))",
        "who ",
        s,
    )
    # Isolate possessives and punctuation in proper nouns; no domain transfer.
    s = re.sub(r"\b([a-z])\.(?=[a-z]\.)", r"\1", s)
    s = re.sub(r"(?<=\w)[‐‑](?=\w)", "-", s)
    # Unknown nouns remain eligible for the name guard.
    s = re.sub(
        r"\b(?:what is|what's|how high is|how low is) (?:the )?(?:likelihood|probability|chance) (?:that |of )?",
        "",
        s,
    )
    return s


def time_reference(text: str, year: int) -> str:
    s = fold(text)
    s = re.sub(
        r"\b(next|previous|last|this|current) (calendar )?year\b",
        lambda m: str(year + {"next": 1, "last": -1, "previous": -1}.get(m[1], 0)),
        s,
    )
    s = re.sub(r"\b(?:calendar )?year (?:of )?(?=(?:19|20)\d\d\b)", "", s)
    # Translate annual markers only. Never guess a fiscal year or equate a rolling season.
    s = re.sub(r"\b((?:19|20)\d\d) calendar year\b", r"\1", s)
    return s


def contextual(text: str, year: int) -> str:
    s = time_reference(text, year)
    if re.search(
        r"\b(?:make|makes|made|reach|reached|advance|advanced|enter|entered|tournament|bracket)\b",
        s,
    ):
        s = re.sub(
            r"\b(?:final|last) (eight|sixteen|thirty two|sixty four|8|16|32|64)\b(?!(?:\s+(?:days?|weeks?|months?|years?|games?|matches?|hours?|minutes?|seasons?|seats?|episodes?))\b)",
            r"round of \1",
            s,
        )
    s = re.sub(r"\bround[ -]?(8|16|32|64)\b", r"round of \1", s)
    s = re.sub(
        r"\b(?:quarter|semi)[ -]final(s?)\b",
        lambda m: m[0].replace("-", "").replace(" ", ""),
        s,
    )
    s = re.sub(
        r"\b(?:make|makes|made|making) (?:it )?(?:to )?(?:the )?(?=(?:quarterfinals?|semifinals?|round of \d+|playoffs?)\b)",
        "reach ",
        s,
    )
    s = re.sub(
        r"\b(?:advance|advances|advanced|advancing|progress|progresses|progressed) (?:to|into) (?:the )?(?=(?:quarterfinals?|semifinals?|round of \d+|playoffs?)\b)",
        "reach ",
        s,
    )
    return s


def normal(raw: str, year: int) -> Scope:

    s = separate_ids(contextual(raw, year)).replace("–", "-").replace("—", "-")
    s = re.sub(r"\b(under|over)[ -](\d{1,2})s\b", r"\1 \2", s)
    s = re.sub(
        r"\b(?:ranked|ranking|ranks|rank) (" + "|".join(ORDINAL) + r")\b",
        lambda m: "rank " + str(ORDINAL.index(m[1]) + 1),
        s,
    )
    s = re.sub(
        r"\b(\d\d)[-/](\d\d)\b(?![-/]\d)",
        lambda m: (
            "20" + m[1] + "-20" + m[2]
            if int(m[1]) >= 13 and int(m[2]) == int(m[1]) + 1
            else m[0]
        ),
        s,
    )
    s = re.sub(
        r"\b(bowl|edition|chapter|episode|part|volume|season|games) ([ivxlc]+)\b",
        lambda m: m[1] + " " + ROMAN.get(m[2], m[2]),
        s,
    )
    s = re.sub(
        r"\b(?:by|until) (?:the )?(?:end of (?:the )?year|year[ -]?end|eoy)\b(?: (?:of )?((?:19|20)\d\d))?",
        lambda m: "by december 31 " + (m[1] or ""),
        s,
    )
    s = re.sub(r"\b((?:19|20)\d\d) (?:end|year[ -]?end)\b", r"december 31 \1", s)
    s = re.sub(r"\b(?:no later than|on or before)\b", "by", s)
    s = re.sub(
        r"\b([a-z][a-z]+)-(\d+)\b",
        lambda m: (
            m[1] + " " + m[2]
            if m[1]
            in {
                "top",
                "under",
                "over",
                "above",
                "below",
                "sub",
                "rank",
                "level",
                "tier",
                "group",
            }
            else m[0]
        ),
        s,
    )
    s = re.sub(r"\b(under|over|below|above) (\d{1,2})s\b", r"\1 \2", s)
    s = re.sub(
        r"\b(?:number|num|no\.)\s*(?=\d|one\b|two\b|three\b|four\b|five\b)", "rank ", s
    )
    s = re.sub(
        r"\b(" + "|".join(ORDINAL) + r")\b(?= (?:rank|place|position)\b)",
        lambda m: str(1 + ORDINAL.index(m[1])) + "th",
        s,
    )
    s = re.sub(
        r"\b(this|next|last|current|previous|past) (?:calendar )?(day|week|year|month|season|quarter)\b",
        lambda m: ("current" if m[1] == "this" else m[1]) + " " + m[2],
        s,
    )
    s = re.sub(
        r"\b(\d+(?:\.\d+)?) ((?:[a-z]+ ){1,2}(?:"
        + UNIT
        + r")) or (more|less|fewer|higher|lower)\b",
        lambda m: (
            ("at least " if m[3] in {"more", "higher"} else "at most ")
            + m[1]
            + " "
            + m[2]
        ),
        s,
    )
    s = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*[- ](yard|mile|inch|foot|point|seat|vote|goal|win|case)\b",
        r"\1 \2",
        s,
    )
    s = re.sub(r"\b(?:qtr|quarter) ([1-4])\b", r"q\1", s)
    s = re.sub(r"\b((?:19|20)\d\d) (?:calendar year|calendar)\b", r"\1", s)
    s = re.sub(r"\b(?:the )?(?:year|month) ending (?:on )?", "through ", s)
    s = re.sub(
        r"\b(?:(?:at )?or )?(?:in excess of|exceeding|greater than|past the) (?=[$€£]?\d)",
        "above ",
        s,
    )
    s = re.sub(r"\b(?:at or above|at or over|no fewer than)\b", "at least", s)
    s = re.sub(r"\b(?:at or under|at or below)\b", "at most", s)
    s = re.sub(r"\b(\d+)\s*(?:pct|per cent)\b", r"\1 percent", s)
    s = re.sub(r"\b(\d+)\s*(?:bp|bps)\b", r"\1 basis points", s)
    s = re.sub(
        r"\b(\d+)\s*[- ](?:d|wk|mo|yr)\b",
        lambda m: (
            m[1]
            + " "
            + {"d": "day", "wk": "week", "mo": "month", "yr": "year"}[
                re.split(r"[ -]", m[0])[-1]
            ]
        ),
        s,
    )
    s = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*(?:percentage|percent)\s*(?:or higher|or more)\b",
        r"at least \1 percent",
        s,
    )
    # A level with no comparison is not a direction. Keep comparison and
    # reporting window attached to a number before interpreting the words.
    s = re.sub(
        r"\b(above|over|under|below|at least|at most) (?:the )?(?:amount|level|price|threshold) (?:of )?(?=[$£€]?\d)",
        r"\1 ",
        s,
    )
    s = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*(?:pct|percent|%)\s*(?:and up|or higher|or more)\b",
        r"at least \1 percent",
        s,
    )
    s = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*(?:pct|percent|%)\s*(?:or lower|or less)\b",
        r"at most \1 percent",
        s,
    )
    s = re.sub(
        r"\b(?:throughout|over) (?:the )?(?:calendar )?year (\d{4})\b", r"in \1", s
    )
    s = plain_language(s)
    s = re.sub(r"\b([a-z]{3})\.(?= )", r"\1", s)
    s = re.sub(r"\b(\d+)(?:st|nd|rd|th) quarter\b", r"q\1", s)
    s = numerals(s)
    s = re.sub(
        r"\b(\d+(?:\.\d+)?)\s*[- ](" + UNIT + r")\b",
        lambda m: m[1] + " " + UNITS[m[2]],
        s,
    )
    s = re.sub(
        r"\b(\d+) (day|month|year|week|hour) (?:moving|rolling|trailing) (?:mean|average|avg)\b",
        r"\1 \2 average",
        s,
    )
    s = re.sub(r"\b(\d+) (?:or better|or greater|and up)\b", r"at least \1", s)
    s = re.sub(r"\b(\d+(?:\.\d+)?) ([a-z]+) or better\b", r"at least \1 \2", s)
    s = re.sub(
        r"\b(\d+(?:\.\d+)?)\+?(?= percent\b)",
        lambda m: ("at least " if m[0].endswith("+") else "") + m[1],
        s,
    )
    s = re.sub(r"\b(\d+(?:\.\d+)?)\s*%\s*\+", r"at least \1%", s)
    s = re.sub(r"\b(\d+(?:\.\d+)?)\+ (?=(?:" + UNIT + r")\b)", r"at least \1 ", s)
    s = re.sub(
        r"\b(\d+) (point|foot|pound)\b",
        lambda m: (
            m[1] + " " + {"point": "points", "foot": "feet", "pound": "pounds"}[m[2]]
        ),
        s,
    )

    s = re.sub(r"\b(?:or higher|or more)\b", "or more", s)
    s = re.sub(r"\b(?:in excess of|greater than|higher than)\b", "above", s)
    s = re.sub(r"\b(?:prior to|earlier than)\b", "before", s)
    s = re.sub(r"\b(\d{4}) q([1-4])\b", r"q\2 \1", s)
    s = re.sub(r"\b(?:(?:a|any|1) )?single (day|week|game)\b", r"a \1", s)
    # An explicit year-end deadline has a known calendar date.
    # A sum over one day differs from a daily average or a weekly sum.
    s = re.sub(r"\b(?:daily|one[ -]day|1[ -]day) (?:total|sum)\b", "1 day", s)
    out = parse(" ".join(s.split()))
    cal = []
    for d in out.calendar:
        if d.mode == "by" and d.year and d.edge == "end" and not (d.quarter or d.month):
            d = Calendar("by", d.year, 12, 31)
        cal.append(d)
    return replace(out, calendar=tuple(cal))


def calendar_ok(a: Calendar, b: Calendar) -> bool:
    if a == b:
        return True
    if end_boundary(a) and end_boundary(a) == end_boundary(b):
        return True
    if a.year and a.year != b.year:
        return False
    if a.edge and a.edge != b.edge:
        return False
    if a.mode and a.mode != b.mode and not (a.mode in {"in", "on"} and not b.mode):
        return False
    if a.day and b.mode not in {"", "on", "as of"} and not a.mode:
        return False
    if a.month and a.month != b.month:
        return False
    if a.quarter and a.quarter != b.quarter:
        return False
    if a.day and a.day != b.day:
        return False
    if a.mode in {"after", "before", "by", "until", "through", "week of"}:
        return (a.month, a.day, a.quarter, a.edge) == (
            b.month,
            b.day,
            b.quarter,
            b.edge,
        )
    return True


def cut_ok(a, b, whole):
    if a.relation != b.relation or a.unit and a.unit != b.unit:
        return False
    if a.n == b.n:
        return a.sign == b.sign or not a.sign and b.sign in {"eq", "ge", "le"}
    if not whole or a.n % 1 or b.n % 1 != Decimal("0.5"):
        return False
    return (
        a.sign in {"", "ge"} and b.sign in {"ge", "gt"} and a.n - b.n == Decimal("0.5")
    ) or (a.sign == "le" and b.sign in {"le", "lt"} and b.n - a.n == Decimal("0.5"))


def compatible(a: Scope, b: Scope) -> bool:
    if not a.valid or not b.valid:
        return False
    if a.calendar and (
        len(a.calendar) != len(b.calendar)
        or any(not calendar_ok(x, y) for x, y in zip(a.calendar, b.calendar))
    ):
        return False
    for attr in ("window", "span", "rate"):
        if getattr(a, attr) and getattr(a, attr) != getattr(b, attr):
            return False
    if a.cuts:
        if len(a.cuts) != len(b.cuts):
            return False
        if not a.window and b.window in {"average", "day", "daily", "week"}:
            return False
        if not a.rate and b.rate:
            return False
        unit = r"\b(?:votes?|goals?|touchdowns?|yards?|people|cases?|seats?|tickets?|wins?|games?)\b"
        whole = bool(re.search(unit, a.rest) and re.search(unit, b.rest))
        if any(not cut_ok(x, y, whole) for x, y in zip(a.cuts, b.cuts)):
            return False
    return True

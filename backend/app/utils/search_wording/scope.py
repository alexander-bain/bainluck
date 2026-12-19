"""Parse calendar, window and count separately. Never infer dates from the clock."""

from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

MONTHS = {
    n.lower(): i
    for i in range(1, 13)
    for n in (calendar.month_name[i], calendar.month_abbr[i])
}
MONTHS["sept"] = 9
MONTH = "(?:" + "|".join(sorted(MONTHS, key=len, reverse=True)) + ")"
YEAR = r"(?:19|20)\d\d"
MODE = r"week of|as of|no later than|on or before|before|after|by|in|on|during|until|through|from|since"
CAL = re.compile(
    rf"\b(?:({MODE}) )?(?:(?:the )?(end|start) of )?(?:({MONTH})(?: (\d{{1,2}})\b)?(?: ({YEAR}))?|({YEAR})|q([1-4])(?: ({YEAR}))?)\b"
)
SIMPLE = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
NUMS = {
    **{w: i for i, w in enumerate(SIMPLE)},
    **{w: i * 10 for i, w in enumerate(TENS, 2)},
}
SCALES = {
    "hundred": 100,
    "thousand": 10**3,
    "million": 10**6,
    "billion": 10**9,
    "trillion": 10**12,
}
WORDS = re.compile(r"\b(?:" + "|".join(NUMS | SCALES) + r")\b")
SIGN = {
    "ge": "at least|no less than|no fewer than|greater than or equal to|>=|≥",
    "le": "at most|no more than|up to|less than or equal to|<=|≤",
    "gt": "greater than|higher than|more than|over|above|exceed(?:s|ed|ing)?|surpass(?:es|ed|ing)?|>",
    "lt": "less than|fewer than|lower than|below|under|<",
    "eq": "exactly|equal to|=",
}
UNITS = {
    "dollar": "usd",
    "dollars": "usd",
    "%": "pct",
    "percent": "pct",
    "percentage points": "pp",
    "points": "point",
    "inch": "inch",
    "inches": "inch",
    "centimeters": "cm",
    "centimetres": "cm",
    "cm": "cm",
    "mm": "mm",
    "mph": "mph",
    "miles": "mile",
    "kilometers": "km",
    "km": "km",
    "degrees": "degree",
    "°f": "fahrenheit",
    "°c": "celsius",
    "kg": "kg",
    "pounds": "lb",
    "lbs": "lb",
    "meters": "m",
    "metres": "m",
    "feet": "ft",
    "ft": "ft",
    "basis points": "bp",
}
QUANTITY = re.compile(
    r"(?<![\w.])(?:(ge|le|gt|lt|eq) *)?([$€£])? *(-?\d+(?:\.\d+)?)(?!\w|\.\d)"
    r"(?: *(percentage points|basis points|%|°[cf]|(?:"
    + "|".join(UNITS)
    + r")\b))?(?: *(\+|or more\b|or higher\b|and above\b|or less\b|or fewer\b|or lower\b))?"
)


def fold(s: str) -> str:
    s = "".join(
        c
        for c in unicodedata.normalize("NFKD", s.casefold())
        if not unicodedata.combining(c)
    )
    return " ".join(
        s.replace("’", "'")
        .replace("“", '"')
        .replace("”", '"')
        .replace("−", "-")
        .split()
    )


def numerals(s: str) -> str:
    s = re.sub(r"\b\d{1,3}(?:,\d{3})+\b", lambda m: m[0].replace(",", ""), s)
    s = re.sub(
        r"\b(\d+(?:\.\d+)?) *(k|m|mn|b|bn|tn)\b",
        lambda m: (
            m[1]
            + " "
            + dict(
                k="thousand",
                m="million",
                mn="million",
                b="billion",
                bn="billion",
                tn="trillion",
            )[m[2]]
        ),
        s,
    )
    s = re.sub(r"\b(\d+)(?:st|nd|rd|th)\b", r"\1", s)
    s = re.sub(
        r"\b(" + "|".join(TENS) + r")-(" + "|".join(SIMPLE[1:10]) + r")\b", r"\1 \2", s
    )

    def word(m: re.Match) -> str:
        if m[0] in SCALES:
            return m[0]
        return str(NUMS[m[0]])

    # Decode cardinal phrases first. A numeral next to a unit, calendar
    # day or another unrelated digit is never glued onto the preceding cut.
    lex = "|".join(NUMS | SCALES)
    phrase = rf"\b(?:{lex})(?: (?:and )?(?:{lex}))+\b"

    def cardinal(m: re.Match) -> str:
        parts = m[0].split()
        if not any(k in SCALES for k in parts):
            if len(parts) != 2 or parts[0] not in TENS or parts[1] not in SIMPLE[1:10]:
                return m[0]
        partial = total = 0
        last_scale = 10**15
        for w in m[0].split():
            if w == "and":
                continue
            if w in NUMS:
                partial += NUMS[w]
            elif w == "hundred":
                partial = (partial or 1) * 100
            elif SCALES[w] < last_scale:
                last_scale = SCALES[w]
                total += (partial or 1) * last_scale
                partial = 0
            else:
                return m[0]
        return str(total + partial)

    s = re.sub(phrase, cardinal, s)
    s = WORDS.sub(word, s)
    return re.sub(
        r"\b(\d+(?:\.\d+)?) (" + "|".join(SCALES) + r")\b",
        lambda m: format(Decimal(m[1]) * SCALES[m[2]], "f"),
        s,
    )


@dataclass(frozen=True, slots=True)
class Calendar:
    mode: str
    year: int
    month: int = 0
    day: int = 0
    quarter: int = 0
    edge: str = ""


@dataclass(frozen=True, slots=True)
class Cut:
    n: Decimal
    sign: str
    unit: str
    relation: str = ""


@dataclass(frozen=True, slots=True)
class Scope:
    rest: str
    calendar: tuple[Calendar, ...]
    window: str
    span: str
    rate: str
    cuts: tuple[Cut, ...]
    valid: bool


def parse(raw: str) -> Scope:
    s = fold(raw)
    s = re.sub(r"\b(\d{4})[-/](\d\d?)[-/](\d\d?)\b", r"\2/\3/\1", s)
    s = re.sub(r"\b(\d\d?)-(\d\d?)-(\d{4})\b", r"\1/\2/\3", s)
    s = re.sub(r"\bq([1-4])[- ]?(\d{4})\b", r"q\1 \2", s)
    s = re.sub(
        r"\b(first|second|third|fourth) quarter(?: of)?\b",
        lambda m: "q" + str("first second third fourth".split().index(m[1]) + 1),
        s,
    )
    s = re.sub(r"\bs(\d{1,2})\b", r"season \1", s)
    s = numerals(s)
    s = re.sub(r"\busd *(?=\d)", "$", s)
    s = re.sub(r"\b(\d+(?:\.\d+)?) *usd\b", r"$\1", s)
    s = re.sub(
        r"\bdegrees? *(f(?:ahrenheit)?|c(?:elsius)?)\b", lambda m: "°" + m[1][0], s
    )
    s = re.sub(r"\bper cent\b", "percent", s)
    s = re.sub(r"\b(\d{1,2})[- ]day rolling (avg|mean|average)\b", r"\1-day average", s)
    s = re.sub(
        r"\b(\d{1,2}) days? (?:moving |rolling )?average\b", r"\1-day average", s
    )
    valid = not re.search(
        r"\d,\d|\d\.\d+\.|\d+[-–]\d|\+\+|(?:\d|\.)[./]\d+/",
        re.sub(r"\b\d{1,2}/\d{1,2}/(?:\d{4}|\d\d)\b", "", s),
    )

    def numeric_date(m: re.Match) -> str:
        nonlocal valid
        month, day = map(int, m.groups()[:2])
        if not (1 <= month <= 12):
            if 1 <= day <= 12 and month > 12:
                month, day = day, month
            else:
                valid = False
                return " "
        year = m[3] or ""
        return f"{calendar.month_name[month].lower()} {day} " + (
            "20" + year if len(year) == 2 else year
        )

    s = re.sub(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d\d))?\b", numeric_date, s)
    s = re.sub(r"(?<=[a-z])\.(?=\s|$)|,(?=\s|$)", "", s)
    s = re.sub(rf"\b(\d{{1,2}}) (?:of )?({MONTH})\b", r"\2 \1", s)
    s = re.sub(r"\b(?:no later than|on or before)\b", "by", s)
    s = re.sub(r"\bweek (?:starting|beginning|commencing)(?: on)?\b", "week of", s)
    s = re.sub(r"\b(?:whole|entire|full) week of\b", "week of", s)
    s = re.sub(r"\b(?:over|during|for) (?:the )?week of\b", "week of", s)
    s = re.sub(r"\b(?:for|during) (?:the )?month of\b", "in", s)
    s = " ".join(s.split())
    dates = []

    def stamp(m: re.Match) -> str:
        nonlocal valid
        mode, edge, mon, day, y1, y2, q, y3 = m.groups()
        if mon == "may" and not (day or y1 or edge or mode):
            return m[0]
        mo = MONTHS.get(mon, 0)
        year = int(y1 or y2 or y3 or 0)
        d = int(day or 0)
        if day:
            try:
                date(year or 2000, mo, d)
            except ValueError:
                valid = False
        if edge and mo:
            if day or (mo == 2 and not year and edge == "end"):
                valid = False
            d = 1 if edge == "start" else calendar.monthrange(year or 2000, mo)[1]
            edge = ""
        mode = {"no later than": "by", "on or before": "by", "during": "in"}.get(
            mode, mode or ""
        )
        dates.append(Calendar(mode, year, mo, d, int(q or 0), edge or ""))
        return " "

    # A number marked as a threshold, price or count is not a year.
    s = CAL.sub(
        lambda m: (
            m[0]
            if m[6]
            and not m[1]
            and (
                re.search(
                    r"[$€£<>] *$|(?:at least|more than|below|over|above|under) $",
                    s[max(0, m.start() - 14) : m.start()],
                )
                or re.match(
                    r"\+|%| (?:units?|points?|items?|people|votes?)\b", s[m.end() :]
                )
            )
            else stamp(m)
        ),
        s,
    )
    s = re.sub(r"\b(?:avg|mean|averages|averaging|averaged)\b", "average", s)
    s = re.sub(r"\b(?:7[ -]day|weekly) (?:total|sum)\b", "1 week", s)
    spans = re.findall(
        r"\b(\d+)[ -](day|hour|week|month|year)s?(?= (?:rolling )?average\b)", s
    )
    if len(spans) > 1:
        valid = False
    span = "".join(spans[0]) if spans else ""
    s = re.sub(
        r"\b\d+[ -](?:day|hour|week|month|year)s? (?=(?:rolling )?average\b)", " ", s
    )
    average = bool(re.search(r"\baverage\b", s))
    rate = ""
    if average or re.search(r"\bper (?:day|week|month|year)\b", s):
        rates = re.findall(r"\b(?:a|per|each) (day|week|month|year)\b", s)
        if len(rates) > 1:
            valid = False
        rate = rates[0] if rates else ""
        s = re.sub(r"\b(?:a|per|each) (day|week|month|year)\b", " ", s)
    day_pat = r"\b(?:(?:a|any|1)(?: single)? |single |1-)(?:day|date)\b"
    week_pat = r"\b(?:(?:a|any|1|whole|entire|full)(?: single)? |single |1-)week\b"
    daily = bool(re.search(day_pat, s))
    weekly = bool(re.search(week_pat, s))
    every = bool(re.search(r"\b(?:each day|every day|daily)\b", s))
    total = bool(re.search(r"\b(?:total|combined|aggregate|weekly)\b", s))
    if sum([daily, weekly, average, every]) > 1 or (total and (average or every)):
        valid = False
    window = (
        "average"
        if average
        else (
            "day"
            if daily
            else (
                "daily"
                if every
                else (
                    "week"
                    if weekly or any(d.mode == "week of" for d in dates)
                    else "total" if total else ""
                )
            )
        )
    )
    s = re.sub(
        rf"{day_pat}|{week_pat}|\b(?:total|combined|aggregate|weekly|rolling average|average|every day|each day|daily)\b",
        " ",
        s,
    )
    for sign, expr in SIGN.items():
        s = re.sub(rf"(?<!\w)(?:{expr})(?= *[$€£]?-?\d)", f" {sign} ", s)
    # Normalize suffix comparisons before looking for the unit.
    s = re.sub(
        r"(?<![\w.])(\d+(?:\.\d+)?) (or more|or higher|and above|or less|or lower|or fewer)\b",
        lambda m: (
            ("le " if m[2] in {"or less", "or lower", "or fewer"} else "ge ") + m[1]
        ),
        s,
    )
    s = re.sub(
        r"(?<![\w.])(\d+(?:\.\d+)?)\+ (?=(?:inch(?:es)?|cm|km|meters|feet|percent|dollars)\b)",
        r"ge \1 ",
        s,
    )
    cuts = []

    def number(m: re.Match) -> str:
        nonlocal valid
        op, currency, n, unit, suffix = m.groups()
        if suffix and op:
            valid = False
        if suffix:
            op = "le" if suffix in {"or less", "or lower", "or fewer"} else "ge"
        if (
            currency
            and unit
            and UNITS[unit] != {"$": "usd", "€": "eur", "£": "gbp"}[currency]
        ):
            valid = False
        u = {"$": "usd", "€": "eur", "£": "gbp"}.get(currency, UNITS.get(unit, ""))
        rel = re.search(r"\b(by|to|from|at)\s*$", s[: m.start()].rstrip())
        relation = (
            rel[1]
            if rel
            and re.search(
                r"\b(?:rais\w*|rise\w*|increas\w*|decreas\w*|drop\w*|fall\w*|hike\w*|cut\w*|lower\w*|jump\w*|grow\w*|shrink\w*|chang\w*)\b",
                s[: m.start()],
            )
            else ""
        )
        cuts.append(
            Cut(Decimal(n), op or ("eq" if Decimal(n) == 0 else ""), u, relation)
        )
        return " "

    rest = " ".join(QUANTITY.sub(number, s).split())
    if re.search(
        r"[$€£<>%=≤≥+]|\b(?:at least|at most|fewer than|more than|greater than|less than|exactly)\b",
        rest,
    ):
        valid = False
    return Scope(rest, tuple(dates), window, span, rate, tuple(cuts), valid)

"""Scope the submitted search's already loaded markets. No extra reads."""

from __future__ import annotations

import re

from app.utils.market_display_name import futures_reader_name
from app.utils.search_match_class import tokens

_LINE = re.compile(
    r"\b(?:spread|handicap|money\s?line|betting line|over/under|o/u)\b|[+-]\d+\.5\b",
    re.I,
)
_YEAR = re.compile(r"(?:19|20)\d{2}")
_REWRITES = (
    (r"\bacademy awards?\b", "oscars"),
    (r"\bsan francisco\b", "sf"),
    (r"\bice hockey\b", "hockey"),
    (r"\bpostseason\b", "playoffs"),
    (r"\b(?:home prices?|housing)\b", "median home value"),
    (r"\bvisitors?\b", "visits"),
    (r"\bforecast\b", "weather"),
)


def interpreted(text):
    for pattern, replacement in _REWRITES:
        text = re.sub(pattern, replacement, text, flags=re.I)
    return text


def is_line(market):
    return str(getattr(market, "market_type", "")).lower() in {
        "spread",
        "spreads",
        "moneyline",
        "total",
        "totals",
        "over_under",
        "handicap",
    } or bool(_LINE.search(market.name or ""))


def _fits(market, words, alternatives):
    # Never borrow a year from settlement, or assemble a name across two options.
    title = market.name or ""
    own = set(tokens(title))
    if "presidential" in own:
        own.add("president")
    display = futures_reader_name(market)
    if display != title:
        own.update(tokens(display))
    if any(_YEAR.fullmatch(t) for t in words - own):
        return False
    if "best" in words and words & {"actor", "actress"} and "supporting" in own - words:
        return False
    category = (
        getattr(market, "llm_sport_category", None)
        or getattr(market, "category", None)
        or ""
    )
    own.update(tokens(category))
    if "sf" in words and "sf" in own and "metro" not in own and "median" in words:
        return False
    if category == "politics" and own & {"district", "house", "senate"}:
        own.add("election")
    ticker = str(getattr(market, "external_id", None) or "").lower()
    own.update(
        w
        for w in words
        if w in {"nfl", "mlb", "nba", "nhl", "wnba", "mls", "ncaaf", "ncaab", "epl"}
        and ticker.startswith("kx" + w)
    )
    missing = words - own
    if not missing or any(alt and alt <= own for alt in alternatives):
        return True
    for option in getattr(market, "outcomes", None) or ():
        label = option.name or ""
        if label.lower() in {"yes", "no", "other", "unknown", "none"}:
            continue
        opt = set(tokens(label))
        if missing <= opt and (
            words <= opt
            or any(len(t) > 1 and not t.isnumeric() for t in (words & own) - opt)
        ):
            return True
    return False


def scoped_markets(
    markets, query, expanded, aliases=(), *, raw_query=None, nicknames=()
):
    """Preserve the existing rank within a scope and all equal exact titles."""
    if not markets:
        return []
    key = " ".join((raw_query or query).casefold().split()).rstrip("?!")

    def exact(m):
        return any(
            key == " ".join((s or "").casefold().split()).rstrip("?!")
            for s in (m.name, futures_reader_name(m))
        )

    words = set(tokens(interpreted(query)))
    # Preserve proper names ending in s when a month abbreviation collides.
    months = {
        w[:-1]
        for w in re.findall(r"\b\w+s\b", query.lower())
        if w[:-1]
        in {"jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "oct", "nov", "dec"}
    }
    if not words:
        return markets

    alternatives = [set(tokens(" ".join(a))) for a in aliases]
    for term, expansion in expanded:
        if expansion and set(tokens(term)) <= words:
            alternatives.append((words - set(tokens(term))) | set(tokens(expansion)))
    exact_ids = {m.id for m in markets if exact(m)}
    output = []
    for m in markets:
        if m.id in exact_ids:
            output.append(m)
            continue
        if exact_ids and any(
            words <= set(tokens(t)) for t in (m.name, futures_reader_name(m))
        ):
            continue
        if months and any(
            re.search(rf"\b{month}\b", m.name, re.I)
            and not re.search(rf"\b{month}s\b", m.name, re.I)
            for month in months
        ):
            continue
        scoped = [
            set(tokens(" ".join(a)))
            for cat, a in nicknames
            if getattr(m, "llm_sport_category", None) == cat
        ]
        if _fits(m, words, alternatives + scoped):
            output.append(m)
    return output


def order_markets(markets, query, unpriced):
    """Stable within each band. A line cannot create a topic answer alone."""
    if _LINE.search(query) or any(
        query.casefold().strip() == (m.name or "").casefold().strip() and is_line(m)
        for m in markets
    ):
        return sorted(markets, key=unpriced)
    ordinary, lines = [], []
    for market in markets:
        (lines if is_line(market) else ordinary).append(market)
    if not ordinary:
        return []
    if all(unpriced(m) for m in ordinary):
        return ordinary + [m for m in lines if unpriced(m)]
    return sorted(ordinary + lines, key=unpriced)

"""Weather markets API endpoints.

Serves prediction-market weather data from Kalshi and Polymarket,
organized into featured markets, city temperature distributions,
rain forecasts, natural disaster events, climate dashboards, and wildcards.
"""

import json
import logging
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Optional, Sequence

from fastapi import APIRouter, Depends
from sqlalchemy import select, or_, not_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
from app.services import get_db
from app.utils.cross_source_matching import group_markets_by_group_id
from app.utils.futures_liveness import leg_is_graded
from app.utils.ladder_headline import ladder_median_row
from app.utils.market_display_name import clean_served_questions
from app.utils.market_staleness import should_exclude_from_featured, is_title_implied_stale

logger = logging.getLogger(__name__)

router = APIRouter()

# #12126 / #12128 / #11949 — normalize a mutually-exclusive field only when it
# holds at least 90% of the probability mass and has no blank outcome labels.
SPECIALTY_FIELD_MASS_MIN = 0.9


async def _read_weather_cache(sub_key: str):
    """Try to read a cached weather sub-endpoint response from Redis."""
    from app.tasks.redis_state import get_async_redis_client

    try:
        rc = get_async_redis_client()
        cached = await rc.get(f"bainluck:category:weather:{sub_key}")
        await rc.aclose()
        if cached:
            return json.loads(cached)
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Tag classification helpers
# ---------------------------------------------------------------------------

_TAG_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\brain\b", re.I), "Daily rain"),
    (re.compile(r"\bhurricane\b", re.I), "Hurricane"),
    (re.compile(r"\b(?:earthquake|quake)\b", re.I), "Seismic"),
    (re.compile(r"\btornado\b", re.I), "Tornado"),
    (re.compile(r"\b(?:temperature|°)\b", re.I), "Temperature"),
    (re.compile(r"\b(?:hottest|climate|CO2)\b", re.I), "Climate"),
    (re.compile(r"\b(?:volcano|solar|arctic)\b", re.I), "Wild card"),
]


def _derive_tag(name: str) -> str:
    """Derive a category tag from a market name."""
    for pat, tag in _TAG_PATTERNS:
        if pat.search(name):
            return tag
    return "Weather"


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _format_closes(dt: datetime | None) -> str | None:
    """Format a resolution_date as 'Tue, Apr 21'."""
    if dt is None:
        return None
    return dt.strftime("%a, %b %d").replace(" 0", " ")


def _highest_probability(market: FuturesMarket) -> float:
    """Highest ``current_probability`` among a market's outcomes, 0-1.

    #6616 — THE RAW VALUE IS THE ONE THE PAGE CANNOT RECOVER. Every weather card
    prints a whole percent, and the rounding that produces it moves a probability
    across a boundary it is not on: four cities stored at ``0.995000`` on OPEN
    markets printed ``100%``, and 96 city-distribution rows priced as low as
    ``0.000500`` printed ``0``. That is the class ``lib/probabilityDisplay.ts``
    exists to refuse ("rounding may never move a probability across a boundary it
    is not on"), and the client could not apply the rule here because this route
    served an ``int`` — a served ``100`` and a genuine certainty are the same
    bytes once the decimal is gone.

    So the scan is split: the raw probability is what the payload carries beside
    the integer, and the integer is derived from it here rather than computed a
    second time somewhere else.
    """
    best = 0.0
    for o in market.outcomes:
        p = float(o.current_probability or 0)
        if p > best:
            best = p
    return best


def _highest_prob(market: FuturesMarket) -> float:
    """Return the highest current_probability among a market's outcomes, as 0-100 int."""
    return round(_highest_probability(market) * 100)


def _market_source(market: FuturesMarket) -> str:
    """Return normalized source string."""
    return (market.source or "").lower()


# ---------------------------------------------------------------------------
# Shared base query
# ---------------------------------------------------------------------------

def _open_weather_query():
    """Return a base select for open weather markets with outcomes eagerly loaded.

    Excludes:
    - Non-open markets (resolved, suspended, closed)
    - Markets whose resolution_date is in the past (zombie markets)
    - Markets not updated in the last 7 days (stale)
    - Markets we hold no price for (see below)
    - Health/pandemic markets misclassified as weather by the LLM
    """
    now = datetime.now(timezone.utc)
    stale_cutoff = now - timedelta(days=7)
    # Every weather card prints a probability, and every one of them derives it
    # from a scan that opens at 0.0 (`_highest_prob`). A market carrying no
    # priced outcome therefore renders as a confident red 0% — the most wrong
    # number available — rather than as the absence it is. Six of those were on
    # the live page: four "Number of tornadoes in <month> 2026?", the 6.0+
    # earthquake market, and NYC monthly rainfall. Absence is not zero, so a
    # market with nothing priced never reaches a card; the sections' existing
    # empty states say so honestly instead.
    #
    # The predicate is IS NOT NULL, not > 0: a genuine 0.0 IS a price, and a
    # market the venue prices at zero keeps its row.
    has_priced_outcome = (
        select(FuturesOutcome.id)
        .where(
            FuturesOutcome.market_id == FuturesMarket.id,
            FuturesOutcome.current_probability.is_not(None),
        )
        .exists()
    )
    return (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(
            FuturesMarket.llm_sport_category == "weather",
            FuturesMarket.status == "open",
            or_(
                FuturesMarket.resolution_date.is_(None),
                FuturesMarket.resolution_date > now,
            ),
            FuturesMarket.updated_at >= stale_cutoff,
            has_priced_outcome,
            # Exclude health/pandemic markets misclassified as weather
            not_(FuturesMarket.name.ilike("%pandemic%")),
            not_(FuturesMarket.name.ilike("%bird flu%")),
            not_(FuturesMarket.name.ilike("%h5n1%")),
            not_(FuturesMarket.name.ilike("%virus outbreak%")),
            not_(FuturesMarket.name.ilike("%epidemic%")),
            not_(FuturesMarket.name.ilike("%monkeypox%")),
            not_(FuturesMarket.name.ilike("%mpox%")),
            not_(FuturesMarket.name.ilike("%ebola%")),
            not_(FuturesMarket.name.ilike("%hantavirus%")),
            not_(FuturesMarket.name.ilike("%vaccine%")),
            not_(FuturesMarket.name.ilike("%measles%")),
            not_(FuturesMarket.name.ilike("%screwworm%")),
        )
    )


# ---------------------------------------------------------------------------
# City coordinate lookup (visual positions for map, not lat/lng)
# ---------------------------------------------------------------------------

CITY_COORDS: dict[str, dict] = {
    # Americas
    "nyc": {"name": "New York", "region": "Americas", "x": 30.8, "y": 41},
    "la": {"name": "Los Angeles", "region": "Americas", "x": 18.8, "y": 45.4},
    "miami": {"name": "Miami", "region": "Americas", "x": 31.2, "y": 51},
    "chicago": {"name": "Chicago", "region": "Americas", "x": 26, "y": 38},
    "sf": {"name": "San Francisco", "region": "Americas", "x": 16.5, "y": 42},
    "dallas": {"name": "Dallas", "region": "Americas", "x": 24.5, "y": 47},
    "toronto": {"name": "Toronto", "region": "Americas", "x": 29, "y": 37},
    "mexico_city": {"name": "Mexico City", "region": "Americas", "x": 22.6, "y": 53},
    "sao_paulo": {"name": "São Paulo", "region": "Americas", "x": 35, "y": 67},
    "buenos_aires": {"name": "Buenos Aires", "region": "Americas", "x": 33, "y": 74},
    "boston": {"name": "Boston", "region": "Americas", "x": 32, "y": 38},
    "atlanta": {"name": "Atlanta", "region": "Americas", "x": 28, "y": 47},
    "houston": {"name": "Houston", "region": "Americas", "x": 24, "y": 51},
    "denver": {"name": "Denver", "region": "Americas", "x": 21, "y": 42},
    "seattle": {"name": "Seattle", "region": "Americas", "x": 17, "y": 34},
    "phoenix": {"name": "Phoenix", "region": "Americas", "x": 19.5, "y": 47},
    "minneapolis": {"name": "Minneapolis", "region": "Americas", "x": 24, "y": 36},
    "philadelphia": {"name": "Philadelphia", "region": "Americas", "x": 31, "y": 40},
    "las_vegas": {"name": "Las Vegas", "region": "Americas", "x": 19, "y": 45},
    "okc": {"name": "Oklahoma City", "region": "Americas", "x": 23.5, "y": 45},
    "san_antonio": {"name": "San Antonio", "region": "Americas", "x": 23, "y": 50},
    "new_orleans": {"name": "New Orleans", "region": "Americas", "x": 26, "y": 50},
    "dc": {"name": "Washington DC", "region": "Americas", "x": 30.5, "y": 42},
    "austin": {"name": "Austin", "region": "Americas", "x": 23.5, "y": 49},
    "panama_city": {"name": "Panama City", "region": "Americas", "x": 26.5, "y": 55},
    # Europe
    "london": {"name": "London", "region": "Europe", "x": 49, "y": 33},
    "paris": {"name": "Paris", "region": "Europe", "x": 50, "y": 34},
    "madrid": {"name": "Madrid", "region": "Europe", "x": 48, "y": 38},
    "munich": {"name": "Munich", "region": "Europe", "x": 52, "y": 33},
    "moscow": {"name": "Moscow", "region": "Europe", "x": 57, "y": 28},
    "istanbul": {"name": "Istanbul", "region": "Europe", "x": 55, "y": 39},
    "amsterdam": {"name": "Amsterdam", "region": "Europe", "x": 50.5, "y": 31},
    "helsinki": {"name": "Helsinki", "region": "Europe", "x": 54, "y": 26},
    "ankara": {"name": "Ankara", "region": "Europe", "x": 56, "y": 41},
    "warsaw": {"name": "Warsaw", "region": "Europe", "x": 53, "y": 30},
    "milan": {"name": "Milan", "region": "Europe", "x": 51, "y": 36},
    # Asia
    "tokyo": {"name": "Tokyo", "region": "Asia", "x": 83, "y": 39},
    "seoul": {"name": "Seoul", "region": "Asia", "x": 81, "y": 38},
    "beijing": {"name": "Beijing", "region": "Asia", "x": 78, "y": 37},
    "shanghai": {"name": "Shanghai", "region": "Asia", "x": 80, "y": 42},
    "hong_kong": {"name": "Hong Kong", "region": "Asia", "x": 79, "y": 49},
    "singapore": {"name": "Singapore", "region": "Asia", "x": 77, "y": 58},
    "lucknow": {"name": "Lucknow", "region": "Asia", "x": 71, "y": 48},
    "manila": {"name": "Manila", "region": "Asia", "x": 83, "y": 54},
    "jakarta": {"name": "Jakarta", "region": "Asia", "x": 79, "y": 60},
    "karachi": {"name": "Karachi", "region": "Asia", "x": 69, "y": 49},
    "tel_aviv": {"name": "Tel Aviv", "region": "Asia", "x": 57, "y": 44},
    "jeddah": {"name": "Jeddah", "region": "Asia", "x": 59, "y": 51},
    "busan": {"name": "Busan", "region": "Asia", "x": 82, "y": 40},
    "shenzhen": {"name": "Shenzhen", "region": "Asia", "x": 79, "y": 51},
    "kuala_lumpur": {"name": "Kuala Lumpur", "region": "Asia", "x": 77, "y": 56},
    "taipei": {"name": "Taipei", "region": "Asia", "x": 81, "y": 48},
    "chengdu": {"name": "Chengdu", "region": "Asia", "x": 76, "y": 44},
    "chongqing": {"name": "Chongqing", "region": "Asia", "x": 77, "y": 45},
    "wuhan": {"name": "Wuhan", "region": "Asia", "x": 78, "y": 44},
    # Africa
    "cape_town": {"name": "Cape Town", "region": "Africa", "x": 52, "y": 71},
    "lagos": {"name": "Lagos", "region": "Africa", "x": 50, "y": 57},
    # Oceania
    "wellington": {"name": "Wellington", "region": "Oceania", "x": 92.5, "y": 76},
}

_CITY_ALIASES: dict[str, str] = {
    "new york": "nyc", "nyc": "nyc", "new york city": "nyc",
    "los angeles": "la", "la": "la",
    "miami": "miami", "chicago": "chicago",
    "san francisco": "sf", "dallas": "dallas",
    "toronto": "toronto", "mexico city": "mexico_city",
    "são paulo": "sao_paulo", "sao paulo": "sao_paulo",
    "buenos aires": "buenos_aires",
    "boston": "boston", "atlanta": "atlanta",
    "houston": "houston", "denver": "denver",
    "seattle": "seattle", "phoenix": "phoenix",
    "minneapolis": "minneapolis", "philadelphia": "philadelphia",
    "las vegas": "las_vegas",
    "oklahoma city": "okc", "san antonio": "san_antonio",
    "new orleans": "new_orleans",
    "washington": "dc", "washington dc": "dc",
    "austin": "austin", "panama city": "panama_city",
    "london": "london", "paris": "paris",
    "madrid": "madrid", "munich": "munich",
    "moscow": "moscow", "istanbul": "istanbul",
    "amsterdam": "amsterdam", "helsinki": "helsinki",
    "ankara": "ankara", "warsaw": "warsaw", "milan": "milan",
    "tokyo": "tokyo", "seoul": "seoul",
    "beijing": "beijing", "shanghai": "shanghai",
    "hong kong": "hong_kong", "singapore": "singapore",
    "lucknow": "lucknow", "manila": "manila",
    "jakarta": "jakarta", "karachi": "karachi",
    "tel aviv": "tel_aviv", "jeddah": "jeddah",
    "busan": "busan", "shenzhen": "shenzhen",
    "kuala lumpur": "kuala_lumpur", "taipei": "taipei",
    "chengdu": "chengdu", "chongqing": "chongqing",
    "wuhan": "wuhan",
    "cape town": "cape_town", "lagos": "lagos",
    "wellington": "wellington",
}

_FAHRENHEIT_CITIES = {
    "nyc", "la", "miami", "chicago", "sf", "dallas", "boston", "atlanta",
    "houston", "denver", "seattle", "phoenix", "minneapolis", "philadelphia",
    "las_vegas", "okc", "san_antonio", "new_orleans", "dc", "austin",
}

# Temperature market name patterns
_TEMP_MARKET_RE = re.compile(
    r"(?:highest\s+temperature\s+in|temperature\s+(?:on|in|at))\s+(.+?)(?:\s+on\s+|\s+in\s+)",
    re.I,
)


#: Every alias as a whole word, longest first (#9255). A bare substring test
#: filed "Manila", "Dallas", "Atlanta", "Milan", "Kuala Lumpur", "Las Vegas",
#: "Oklahoma City" and "Philadelphia" under the 2-letter alias "la", so the Los
#: Angeles pin served Manila's ladder and those eight cities never reached the
#: map. Longest first so "washington dc" wins over "washington".
_CITY_ALIAS_RES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?<![a-z])" + re.escape(alias) + r"(?![a-z])"), city_id)
    for alias, city_id in sorted(_CITY_ALIASES.items(), key=lambda kv: -len(kv[0]))
]


def _resolve_city(name: str) -> str | None:
    """Try to extract and resolve a city name from a market name to a canonical city id."""
    name_lower = name.lower()
    for pattern, city_id in _CITY_ALIAS_RES:
        if pattern.search(name_lower):
            return city_id
    return None


# ---------------------------------------------------------------------------
# Rain helpers
# ---------------------------------------------------------------------------

def _rain_icon(probability: float) -> str:
    """Return an icon based on rain probability, 0-1.

    #6616 — THE ICON IS A CLAIM TOO. This took the ROUNDED percent, so its top
    arm (``>= 100``, the umbrella that says "it is raining, full stop") fires on
    a 99.5¢ book: the same half-cent quote that makes the text print ``100%``
    also draws the certainty glyph beside it. Keying the arm on the raw value
    puts the icon under the same rule as the number — a market strictly inside
    (0, 1) is never certain — and leaves every other threshold exactly where it
    was.
    """
    if probability >= 1:
        return "\u2614"   # ☔
    if probability >= 0.65:
        return "\U0001F327"  # 🌧️
    if probability >= 0.35:
        return "\u26C5"   # ⛅
    return "\u2600\uFE0F"  # ☀️


# ---------------------------------------------------------------------------
# Natural event keywords
# ---------------------------------------------------------------------------

_HURRICANE_RE = re.compile(r"\bhurricane\b", re.I)
_EARTHQUAKE_RE = re.compile(r"\b(?:earthquake|quake)\b", re.I)
_TORNADO_RE = re.compile(r"\btornado(?:es)?\b", re.I)

# ---------------------------------------------------------------------------
# Climate keywords
# ---------------------------------------------------------------------------

_CLIMATE_RE = re.compile(
    r"\b(?:hottest|climate|CO2|EV|2030|2050)\b", re.I,
)

# Wildcard keywords. ONE list: get_wildcards selects on it and get_climate
# declines it, so a volcano question renders once, on Wild Cards (#6983).
_WILDCARD_TERMS = ("volcano", "arctic", "solar")
_WILDCARD_RE = re.compile("|".join(_WILDCARD_TERMS), re.I)

# Health/pandemic keywords — these are NOT weather/climate markets even if
# the LLM tagged them as llm_sport_category="weather"
_HEALTH_EXCLUDE_RE = re.compile(
    r"\b(?:pandemic|virus|outbreak|bird\s*flu|h5n1|disease|epidemic"
    r"|infection|covid|monkeypox|ebola|cholera|plague|influenza"
    r"|mpox|tuberculosis|malaria|dengue|zika)\b",
    re.I,
)


# ---------------------------------------------------------------------------
# Cross-source matching — find markets on both Kalshi & Polymarket
# ---------------------------------------------------------------------------

_GARBAGE_OUTCOME_RE = re.compile(
    r"^(?:player|person|candidate|option|party)\s+[A-Z]{1,3}$", re.I
)


def _clean_outcomes(outcomes: list) -> list:
    """Filter garbage placeholder outcomes."""
    return [o for o in outcomes if not _GARBAGE_OUTCOME_RE.match(o.name or "")]


# A leader name that would tell the reader nothing they don't already have.
# "Yes"/"No" only restate the binary framing the question itself carries, so
# naming them adds a word and no information.
_UNINFORMATIVE_LEADER_RE = re.compile(r"^(?:yes|no)$", re.I)


def _adds_to_the_question(name: str, question: str | None) -> bool:
    """Would printing ``name`` under ``question`` tell the reader anything new?

    False when the question already spells out the leader's name, which would
    render the same words twice in two type sizes.

    The match is on WHOLE TOKENS, not a bare substring. Outcome names on these
    markets get very short — "How many large volcano eruptions (VEI >=4) in
    2026?" is priced across the outcomes "0", "1", "2" and "4", and its leader
    is "0" at 71.5%. A substring test finds that "0" inside "2026" and
    suppresses the only word that makes the 72% mean anything.
    """
    normalized = re.sub(r"\s+", " ", name).strip().lower()
    if not normalized:
        return False
    haystack = re.sub(r"\s+", " ", question or "").lower()
    # Lookarounds rather than \b: a name may begin or end with punctuation
    # ("<4m sq km", "41°C or higher"), where \b asserts the opposite thing.
    return re.search(rf"(?<!\w){re.escape(normalized)}(?!\w)", haystack) is None


def _prices_the_negation(outcome) -> bool:
    """Is ``outcome``'s price the price of the question NOT happening?

    True for a bare ``No`` leg, and for a ``_GARBAGE_OUTCOME_RE`` placeholder,
    whose name is not a name and whose price is therefore about nothing the
    reader can see.

    KEPT SEPARATE FROM ``_adds_to_the_question`` ON PURPOSE, and the pair looks
    close enough to merge until you try it. Redundancy and negation are
    different faults with different remedies:

        Will Tropical Storm Lowell strengthen to a hurricane?
            "Tropical Storm Lowell strengthen to a hurricane"  0.88   <- correct
            "Stays a tropical storm"                           0.10

    The dearest leg here repeats the question word for word, so its NAME is not
    worth printing — but 88% is exactly the right number, and a rule that
    refused it would hand the card to a 10% also-ran. A redundant name costs the
    reader a word; a negation costs them the truth. So redundancy suppresses the
    NAME only (``_leader_outcome_name``), and this predicate — negation — is the
    only thing that may move the NUMBER.
    """
    name = (outcome.name or "").strip()
    if not name:
        return True
    if _GARBAGE_OUTCOME_RE.match(name):
        return True
    return bool(re.match(r"^no$", name, re.I))


def _best_non_negated_outcome(market: FuturesMarket):
    """Dearest outcome that is not the question's negation, or None.

    Same scan as ``_leader_outcome`` — same 0.0 floor, same strict ``>`` so the
    first of a tie wins. A bare ``Yes`` leg is eligible: it is a real answer to a
    real question, and on a binary it is THE answer.
    """
    best = None
    best_prob = 0.0
    for outcome in market.outcomes or []:
        if _prices_the_negation(outcome):
            continue
        probability = float(outcome.current_probability or 0)
        if probability > best_prob:
            best_prob = probability
            best = outcome
    return best


def _leader_outcome(market: FuturesMarket):
    """The outcome whose probability ``_highest_prob`` prints, or None.

    The scan deliberately mirrors ``_highest_prob``'s: same ``0.0`` floor, same
    strict ``>`` so the FIRST of a tie wins. Three callers now read it — the
    printed number, the name under it, and the sparkline's capture history —
    and they must not be able to disagree about which outcome the card is
    about, or the line would chart one outcome under another's percentage.
    """
    best = None
    best_prob = 0.0
    for outcome in market.outcomes or []:
        probability = float(outcome.current_probability or 0)
        if probability > best_prob:
            best_prob = probability
            best = outcome
    return best


def _card_outcome(market: FuturesMarket):
    """The outcome a weather CARD is about — the one seam its number, its name
    and its sparkline all read, so the three cannot disagree.

    Normally the market's leader. The exception is the multi-city daily rain
    event, where the leader is the wettest city in America and the card sits
    directly beneath a headline a reader takes personally. `/weather`'s rain
    section already answers that question with **New York's** leg (ux/1076,
    ux/1078) — so on 2026-09-05 the hero would have printed Miami's 83% two
    hundred pixels above a rain card printing NYC's 38% for the same day, the
    same question and the same market. One question, one number: the hero reads
    the leg the rain card reads, through the same rule.

    When NYC carries no price the ordinary leader is returned and the card names
    whichever city it is actually quoting. It is `_select_featured` that then
    declines to LEAD with rain — a card may quote Miami as long as it says
    Miami, but it may not do so under the reader's own question.

    ``_is_daily_rain_market`` and ``_nyc_rain_outcome`` live down with the rest
    of the rain helpers, whose rules they are; calling forward is fine at
    runtime and keeps each rule in one family.

    THE ``No`` LEG NEVER WINS THIS SCAN (#2563). A plain ``_leader_outcome``
    takes the dearest outcome whatever it is named, and ``_leader_outcome_name``
    then refuses to print "Yes"/"No" because on a binary they only restate the
    question. Apart, each rule is right; together they delete the number's
    referent and leave the price of the question's NEGATION sitting under the
    question, in green, behind a nearly full bar. Production, 2026-09-17:

        Which cities face tornado risk on September 16?          98%
        Will a hurricane make landfall in Virginia by Nov 30?     96%

    The first is the price of "No" over 25 cities (2.3% that any city does); the
    second is 95.5% that no hurricane lands (4.5% that one does). Both read to
    any reader as the opposite of what the market says, and 96% under a
    hurricane question is the most alarming number on the page.

    So when the dearest leg prices the NEGATION, the card is about the dearest
    leg that does not — the leading city on a which-city market, the ``Yes`` leg
    on a yes/no one. Nothing else moves: a market whose dearest outcome is a
    real answer keeps it, redundantly named or not.

    Measured over the whole served weather population on 2026-09-17 (405 open
    markets, 95 with "No" dearest), every one of the 95 has such a leg, so the
    final ``or leader`` has no production specimen and exists to preserve
    today's number rather than ship an unexercised withholding path.
    """
    if _is_daily_rain_market(market):
        nyc = _nyc_rain_outcome(market)
        if nyc is not None and nyc.current_probability is not None:
            return nyc

    rung = _ladder_median_rung(market)
    if rung is not None:
        return rung

    leader = _leader_outcome(market)
    if leader is None or not _prices_the_negation(leader):
        return leader

    return _best_non_negated_outcome(market) or leader


def _ladder_median_rung(market: FuturesMarket):
    """The tightest rung a cumulative ladder still calls likely, or None.

    A cumulative ladder's dearest leg is its LOOSEST rung by arithmetic — every
    storm that reaches Category 5 also reached Category 1 — so the leader scan
    quotes the least informative answer the market holds. Production,
    2026-09-28, `/weather` "Hurricane markets" (#9283):

        Hurricane Polo category?   100%  Category 1 or above
        How strong will Hurricane Polo be?  98%  Category 5

    Kalshi prices Polo's "Category 5 or above" rung at 99.5% too; the card
    picked Category 1 because it came first in a five-way tie. Nolo read "100%
    Category 1 or above" over a 83.5% "Category 4 or above" rung, and the ski
    resorts read "opens before Jan 10: 94%" where the market says "before
    Dec 13: 66%".

    So on a ladder the card is about the median: walk the priced rungs from the
    loosest, keep going while each is still >= 50%, and quote the last one. The
    walk stops at the first rung under 50% rather than jumping to any later rung
    over it, so an incoherent ladder (1+ 90%, 2+ 30%, 3+ 60%) can never be read
    as "3+ is likely" over a rung that says it is not. Unpriced rungs take no
    part. When even the loosest priced rung is under 50% there is no median to
    quote and this returns None — the ordinary leader stands, unchanged.

    The walk lives in `app.utils.ladder_headline` since #9531, so the market
    page this card links to quotes the same rung.
    """
    row = ladder_median_row(
        [{"name": o.name, "outcome": o} for o in (market.outcomes or [])],
        question=market.name,
        probability=lambda r: r["outcome"].current_probability,
    )
    return row["outcome"] if row is not None else None


def _card_probability(market: FuturesMarket) -> float:
    """The probability a card is about, 0-1, for the outcome it is about.

    The unrounded twin of ``_card_prob`` and the value the payload carries
    beside it — see ``_highest_probability`` (#6616) for why the integer alone
    cannot be un-rounded by the page.
    """
    outcome = _card_outcome(market)
    if outcome is None or outcome.current_probability is None:
        return _highest_probability(market)
    return float(outcome.current_probability)


def _card_prob(market: FuturesMarket) -> float:
    """The probability a card prints, 0-100, for the outcome it is about.

    Differs from ``_highest_prob`` only on the daily rain event — see
    ``_card_outcome``. The 0.0 floor is kept: a market with nothing priced
    cannot reach a card at all (``_open_weather_query``), so the floor is
    unreachable defence rather than a displayed number.
    """
    return round(_card_probability(market) * 100)


def _outcome_settled_won(outcome) -> bool:
    """Has this outcome been authoritatively settled as a winner (#12093)?"""
    if outcome is None:
        return False
    if getattr(outcome, "is_winner", None) is True:
        return True
    return (
        leg_is_graded(
            getattr(outcome, "is_winner", None),
            getattr(outcome, "resolution_source", None),
        )
        and float(getattr(outcome, "current_probability", None) or 0) >= 1.0
    )


def _card_outcome_settled(market: FuturesMarket) -> bool:
    """Has the outcome behind ``_card_outcome`` been settled as a winner (#12093)?"""
    return _outcome_settled_won(_card_outcome(market))


def _leader_outcome_name(market: FuturesMarket) -> str | None:
    """Name of the outcome whose probability ``_card_prob`` prints, or None.

    A bare percentage is a complete answer only when the question already says
    what the number is about. Production, 2026-08-30: every one of the five
    markets the featured hero rotates was multi-outcome, so the biggest number
    on the weather page had no referent — "Where will it rain on Aug 29, 2026?"
    showed 78% (Minneapolis, of twenty-two cities) and "Major volcano eruption
    in 2026?" showed 68%, which is the price of "At least 2", not of an eruption
    happening at all.

    The test is NOT how many outcomes there are. It was, briefly, and production
    showed why that is wrong: of the 40 open two-outcome weather markets, 39 are
    hurricane-category pairs — "Hurricane Marie category?" priced across
    "Category 4 or above" / "Category 5 or above" — where the bare 95% is the
    least readable number on the page and the outcome name is the whole answer.
    An outcome name earns its place by ADDING to the question, whatever the
    market's shape: a "Yes"/"No" restates it, a name already spelled out in the
    question repeats it, and a `_GARBAGE_OUTCOME_RE` placeholder is not a name.

    Returns None when there is nothing worth naming, so the caller emits a null
    the reader never sees rather than noise under the number.

    The outcome is not chosen here: it comes from ``_card_outcome``, the single
    seam the printed number and the sparkline read too. They must not be able to
    disagree about which outcome the card is about, or it prints a number
    attached to the wrong name — strictly worse than printing no name at all.
    ``TestTheNamedLeaderIsThePrintedNumber`` holds them together.
    """
    best = _card_outcome(market)
    if best is None:
        return None

    name = (best.name or "").strip()
    if not name:
        return None
    if _UNINFORMATIVE_LEADER_RE.match(name) or _GARBAGE_OUTCOME_RE.match(name):
        return None
    # Redundancy suppresses the NAME and nothing else — `_prices_the_negation`
    # has the note on why the number may not follow it.
    if not _adds_to_the_question(name, market.name):
        return None
    return name


# ---------------------------------------------------------------------------
# Leader capture history — the sparkline's ONLY data source (ux/1069, #2960)
# ---------------------------------------------------------------------------
#
# What was here before: nothing. The weather hero and the wild cards each drew
# a 14-point sparkline in which exactly ONE point — the last — was real. The
# other thirteen came from `sparkFrom()`, a seeded LCG in the frontend that
# walked a random-noise path from a random-offset start toward the current
# price. On a site whose whole promise is "this is what the market thinks",
# that line was an invented price history rendered in the same ink as a real
# one, and a reader had no way to tell. Deleted, replaced by these captures.
#
# The rule the replacement obeys: every drawn point is a row in
# `futures_odds_snapshots`, and when there are not enough of them the card
# draws no line at all. There is no placeholder line, no flat line, no ghost.

HISTORY_WINDOW_DAYS = 30

# The old fabricated spark drew 14 points; a real series is downsampled to the
# same budget so the card's geometry is unchanged.
MAX_HISTORY_POINTS = 14

# Below this many real captures the card renders NO sparkline. Two points is a
# straight segment, and a straight segment reads as a trend — it is the same
# lie as the seeded generator, just cheaper to draw. Three is the fewest that
# can show a direction the data actually contains.
MIN_HISTORY_POINTS = 3


def _downsample(points: list[float], limit: int) -> list[float]:
    """Thin ``points`` to AT MOST ``limit``, always keeping the first and last.

    ux/1074, UX-1069-DOWNSAMPLE-LIMIT-CONTRACT: the limit is a hard ceiling, not
    an approximation. The first version spaced ``limit`` indices across the
    series and then unioned in ``len - 1`` to pin the end, which adds a
    ``limit + 1``-th point whenever that last spaced index falls short of the
    end — 15 points out of a 14-point budget for a 15-capture market. The end is
    now pinned by construction: the stride spans the last index, so ``i = 0``
    lands on the first point and ``i = limit - 1`` lands on the last, and the
    set can only shrink from ``limit``, never grow past it.
    """
    if len(points) <= limit:
        return points
    if limit <= 1:
        return points[:1]
    last = len(points) - 1
    step = last / (limit - 1)
    keep = sorted({round(i * step) for i in range(limit)})
    return [points[i] for i in keep]


async def _leader_histories(
    db: AsyncSession, markets: Sequence[FuturesMarket]
) -> dict[int, list[float]]:
    """Real capture history for each market's leader outcome, keyed by market id.

    The series charts the SAME outcome whose probability the card prints
    (``_leader_outcome``), because a line under a number has to be that
    number's line. Markets with fewer than ``MIN_HISTORY_POINTS`` captures are
    absent from the returned dict — the caller emits an empty list and the card
    draws nothing.

    Column select, not entity select: three fields are read and the rows are
    immediately reduced to at most ``MAX_HISTORY_POINTS`` floats, so hydrating
    ORM snapshot objects would buy nothing (same reasoning as politics'
    presidential history, LAT-P023 / #1607).
    """
    wanted: dict[int, tuple[int, str]] = {}
    for m in markets:
        leader = _card_outcome(m)
        if leader is None or leader.id is None:
            continue
        wanted[leader.id] = (m.id, _market_source(m))
    if not wanted:
        return {}

    cutoff = datetime.now(timezone.utc) - timedelta(days=HISTORY_WINDOW_DAYS)
    result = await db.execute(
        select(
            FuturesOddsSnapshot.outcome_id,
            FuturesOddsSnapshot.bookmaker,
            FuturesOddsSnapshot.probability,
        )
        .where(
            FuturesOddsSnapshot.outcome_id.in_(list(wanted.keys())),
            FuturesOddsSnapshot.captured_at >= cutoff,
        )
        .order_by(FuturesOddsSnapshot.captured_at)
    )

    series: dict[int, list[float]] = defaultdict(list)
    for outcome_id, bookmaker, probability in result.all():
        market_id, source = wanted.get(outcome_id, (None, ""))
        if market_id is None or probability is None:
            continue
        # ONE book per line. `FuturesOddsSnapshot.probability` is a raw,
        # vig-inclusive reading from a single bookmaker, never a blend, so
        # interleaving two books' captures by time would turn the gap between
        # them into a sawtooth and render it as movement. The card names one
        # source; the line shows that source's captures and nothing else.
        if (bookmaker or "").lower() != source:
            continue
        series[market_id].append(round(float(probability) * 100, 1))

    return {
        market_id: _downsample(points, MAX_HISTORY_POINTS)
        for market_id, points in series.items()
        if len(points) >= MIN_HISTORY_POINTS
    }


def _is_resolved(market: FuturesMarket) -> bool:
    """A market is effectively resolved if excluded by staleness/extremes."""
    from datetime import datetime, timezone as _tz
    outcomes = sorted(
        (market.outcomes or []),
        key=lambda o: float(o.current_probability or 0),
        reverse=True,
    )
    leader_prob = float(outcomes[0].current_probability) if outcomes and outcomes[0].current_probability else None
    return bool(should_exclude_from_featured(
        market.name, market.llm_sport_category, market.status,
        leader_prob, datetime.now(_tz.utc),
    ))


def _normalize_q(q: str) -> str:
    """Normalize a question for cross-source matching."""
    return re.sub(r"[^a-z0-9 ]+", "", q.lower()).strip()


def _cross_source_row(market: FuturesMarket) -> dict | None:
    """Build a market row suitable for cross-source comparison."""
    outcomes = [
        o for o in _clean_outcomes(list(market.outcomes))
        if (o.name or "").strip()
    ]
    outcomes = sorted(
        outcomes, key=lambda o: float(o.current_probability or 0), reverse=True
    )
    if not outcomes:
        return None
    top = outcomes[:3]
    return {
        "q": market.name,
        "prob": round(float(outcomes[0].current_probability or 0) * 100, 1),
        "src": _market_source(market) or None,
        "market_id": market.id,
        "tag": _derive_tag(market.name or ""),
        "top_outcomes": [
            {
                "name": (o.name or "").strip(),
                "prob": round(float(o.current_probability or 0) * 100, 1),
            }
            for o in top
        ],
        "outcome_count": len(outcomes),
    }


def _find_cross_source(
    all_markets: Sequence[FuturesMarket],
) -> list[dict]:
    """Find markets that exist on both platforms, ranked by disagreement."""
    by_norm: dict[str, dict[str, dict]] = defaultdict(dict)

    for m in all_markets:
        if _is_resolved(m):
            continue
        row = _cross_source_row(m)
        if not row:
            continue
        if row["outcome_count"] <= 2 and row["prob"] > 95:
            continue
        src = _market_source(m)
        if src not in ("kalshi", "polymarket"):
            continue
        norm = _normalize_q(row["q"])
        if norm and src not in by_norm[norm]:
            by_norm[norm][src] = row

    matches = []
    for norm, sources in by_norm.items():
        if "kalshi" not in sources or "polymarket" not in sources:
            continue
        k = sources["kalshi"]
        p = sources["polymarket"]
        delta = round(abs(k["prob"] - p["prob"]), 1)
        matches.append({
            "q": k["q"],
            "kalshi": k["prob"],
            "poly": p["prob"],
            "delta": delta,
            "category": k["tag"],
            "kalshi_market_id": k["market_id"],
            "poly_market_id": p["market_id"],
        })

    matches.sort(key=lambda x: -x["delta"])
    return matches[:8]


# ============================================================================
# 0. Cross-source endpoint
# ============================================================================

@router.get("/cross-source")
async def get_cross_source_cached(db: AsyncSession = Depends(get_db)):
    """Return weather cross-source data (Redis-cached, precomputed hourly)."""
    cached = await _read_weather_cache("cross-source")
    if cached is not None:
        return cached
    return await get_cross_source(db)


async def get_cross_source(db: AsyncSession):
    """Build weather cross-source response from database."""
    result = await db.execute(_open_weather_query())
    all_markets: list[FuturesMarket] = list(result.scalars().unique().all())
    # Collapse Polymarket sub-markets sharing a group_id (BR62 / #487).
    all_markets = group_markets_by_group_id(all_markets)
    return clean_served_questions(_find_cross_source(all_markets))


# ============================================================================
# 1. Featured markets
# ============================================================================

#: Slides the hero carousel rotates through.
_FEATURED_SLOTS = 5
#: How many of them one question-family (``_derive_tag``) may occupy.
_FEATURED_MAX_PER_TAG = 2


def _select_featured(
    scored: Sequence[tuple[float, FuturesMarket]],
    limit: int = _FEATURED_SLOTS,
    max_per_tag: int = _FEATURED_MAX_PER_TAG,
) -> list[FuturesMarket]:
    """Pick the hero's slides from the scored pool, best first.

    Score alone picked them until now, and production on 2026-09-05 shows what
    that gets. The score is ``len(outcomes) / days_to_resolution``, so:

        44.73  27 out  0.60d  Which cities face tornado risk on September 5?
        18.22  11 out  0.60d  Highest temperature in Moscow on September 6?
        18.22  11 out  0.60d  Highest temperature in Manila on September 6?
        18.22  11 out  0.60d  … ELEVEN more, every one of them 18.22
        ~15.1  22 out  1.46d  Where will it rain on Sep 6, 2026?

    Two failures, one line of code apart. The carousel was one tornado market
    plus four arbitrary members of a THIRTEEN-way tie — identical Polymarket
    city-temperature ladders closing at the same instant, so the tie broke on
    database row order and the opening slide was Manila on one load and Miami
    on the next. And the daily rain market, the one question the page's
    headline actually asks, scores below that tie and could never appear at
    all. #3307, the unmet half of #3231.

    So two rules, in this order:

    1. **The headline's subject leads.** Slot 0 is the daily rain market when
       one is eligible AND we hold New York's price for it (``_card_outcome``
       explains why the second clause is not optional). The cap below would let
       rain in around slot 4 on its own; the acceptance is EVERY load, so the
       pin is explicit rather than emergent.
    2. **No family owns the rotation.** At most ``max_per_tag`` slides share a
       ``_derive_tag`` family.

    A cap must never shrink the surface it caps (gotcha #43). When the corpus is
    too narrow to fill five slides under the cap — thirteen temperature markets
    and little else is exactly that corpus — the remainder is backfilled from
    the capped families in score order. Five slides, always, whenever five
    markets are eligible.
    """
    ordered = [market for _score, market in scored]

    lead = next(
        (
            m
            for m in ordered
            if _is_daily_rain_market(m) and _nyc_rain_probability(m) is not None
        ),
        None,
    )

    chosen: list[FuturesMarket] = []
    overflow: list[FuturesMarket] = []
    per_tag: Counter = Counter()

    if lead is not None:
        chosen.append(lead)
        per_tag[_derive_tag(lead.name or "")] += 1

    for m in ordered:
        if m is lead:
            continue
        tag = _derive_tag(m.name or "")
        if per_tag[tag] >= max_per_tag:
            overflow.append(m)
            continue
        per_tag[tag] += 1
        chosen.append(m)

    if len(chosen) < limit:
        chosen.extend(overflow[: limit - len(chosen)])

    return chosen[:limit]


@router.get("/featured")
async def get_featured_cached(db: AsyncSession = Depends(get_db)):
    """Return featured weather markets (Redis-cached, precomputed hourly)."""
    cached = await _read_weather_cache("featured")
    if cached is not None:
        return cached
    return await get_featured(db)


async def get_featured(db: AsyncSession):
    """Build featured weather response from database."""
    query = _open_weather_query()
    result = await db.execute(query)
    markets: list[FuturesMarket] = list(result.scalars().all())

    # Collapse Polymarket sub-markets sharing a group_id (BR62 / #487).
    markets = group_markets_by_group_id(markets)

    # Score markets for "featured-ness":
    # - has outcomes
    # - proximity to resolution_date (sooner = higher)
    # - more outcomes = more interesting
    now = datetime.now(timezone.utc)
    scored: list[tuple[float, FuturesMarket]] = []
    for m in markets:
        if not m.outcomes:
            continue
        # #883 L2-56: never FEATURE a market whose title period is already past
        # (e.g. "Rain in LA in Jun 2026?" in July). Kalshi's resolution_date is
        # the settlement date ~2 weeks into the next month, so the resolution_date
        # DB filter alone keeps these; the title-staleness helper catches them.
        if is_title_implied_stale(
            m.name, m.llm_sport_category, now, resolution_date=m.resolution_date
        ):
            continue
        if m.resolution_date:
            days = (m.resolution_date - now).total_seconds() / 86400
            if days < 0.5:
                continue
        else:
            days = 365
        score = len(m.outcomes) / days
        scored.append((score, m))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = _select_featured(scored)

    histories = await _leader_histories(db, top)

    items = []
    for m in top:
        items.append({
            "q": m.name,
            "prob": _card_prob(m),
            # The unrounded value `prob` is a rounding OF, so the page can apply
            # the boundary rule the integer has already destroyed (#6616). Every
            # weather row that prints a percent carries this beside it; the
            # client falls back to `prob / 100` when it is absent, because the
            # hourly Redis cache can serve a payload built before the field
            # existed — the same contract `leader` and `history` carry below.
            "probability": _card_probability(m),
            # Real captures for the outcome the card is about (`_card_outcome`,
            # the same one `prob` and `leader` read), oldest first — the ONLY
            # thing the hero sparkline may draw. Empty when the market has
            # fewer than MIN_HISTORY_POINTS of them, and the card then draws
            # no line rather than a made-up one (ux/1069, #2960).
            "history": histories.get(m.id, []),
            # Which outcome `prob` belongs to. Always present, explicitly null
            # when there is nothing worth naming — an absent key would be
            # indistinguishable from a payload served out of the pre-UX-P186
            # Redis cache, which the hero must also survive.
            "leader": _leader_outcome_name(m),
            "src": _market_source(m) or None,
            "tag": _derive_tag(m.name),
            "closes": _format_closes(m.resolution_date),
            "market_id": m.id,
        })
    return clean_served_questions(items)


# ============================================================================
# 2. City temperature distributions
# ============================================================================

@router.get("/cities")
async def get_cities_cached(db: AsyncSession = Depends(get_db)):
    """Return city temperature data (Redis-cached, precomputed hourly)."""
    cached = await _read_weather_cache("cities")
    if cached is not None:
        return cached
    return await get_cities(db)


async def get_cities(db: AsyncSession):
    """Build city temperature response from database."""
    query = _open_weather_query().where(
        or_(
            FuturesMarket.name.ilike("Highest temperature in%"),
            FuturesMarket.name.ilike("Highest temperature in%on%"),
        )
    )
    result = await db.execute(query)
    markets: list[FuturesMarket] = list(result.scalars().all())

    # Group markets by city; for each city, keep the latest resolution_date market
    city_markets: dict[str, list[FuturesMarket]] = defaultdict(list)
    for m in markets:
        city_id = _resolve_city(m.name)
        if city_id:
            city_markets[city_id].append(m)

    cities = []
    for city_id, mkts in city_markets.items():
        info = CITY_COORDS.get(city_id)
        if not info:
            continue

        # For cross-source cities, prefer the market with MORE outcomes
        # (Polymarket has 11 buckets, Kalshi has 6 — finer grain is better).
        # Among same-outcome-count markets, prefer latest date.
        mkts_with_outcomes = [m for m in mkts if m.outcomes and m.resolution_date]
        if not mkts_with_outcomes:
            continue
        mkts_with_outcomes.sort(
            key=lambda m: (len(m.outcomes), m.resolution_date),  # type: ignore[arg-type]
            reverse=True,
        )
        chosen = mkts_with_outcomes[0]

        if not chosen.outcomes:
            continue

        dist = []
        mode_prob = 0.0
        mode_label = ""
        sources = set()
        sources.add(_market_source(chosen))

        for o in chosen.outcomes:
            label = (o.name or "").strip()
            if not label:
                continue
            raw = float(o.current_probability or 0)
            p = round(raw * 100)
            sort_key = _extract_sort_temp(label)
            # `probability` is the raw twin of `prob` (#6616). The tails of a
            # city's ladder are where this matters most: 96 rows across 42
            # cities serve `prob: 0` over live prices — Los Angeles quotes both
            # "63°F or below" and "64-65°F" at 0.000500 — and a bucket the panel
            # reads as a flat zero draws no bar and offers no tooltip, which
            # tells a reader the outcome is impossible by omission.
            dist.append(
                {"label": label, "prob": p, "probability": raw, "_sort": sort_key}
            )
            if float(o.current_probability or 0) > mode_prob:
                mode_prob = float(o.current_probability or 0)
                mode_label = label

        if not dist:
            continue

        dist.sort(key=lambda d: d["_sort"])
        for d in dist:
            del d["_sort"]

        await _squeeze_like_the_market_page(db, chosen, dist)

        # Extract numeric mode value from label (e.g., "50-55°F" -> 52.5)
        mode_val = _extract_mode_value(mode_label)
        expected_unit = "F" if city_id in _FAHRENHEIT_CITIES else "C"

        # Detect actual unit from outcome labels — Polymarket markets may use
        # Celsius for cities where we expect Fahrenheit
        all_labels = " ".join(o.name for o in chosen.outcomes)
        data_is_celsius = bool(re.search(r"°C\b|degrees?\s*C\b|celsius", all_labels, re.I))
        data_is_fahrenheit = bool(re.search(r"°F\b|degrees?\s*F\b|fahrenheit", all_labels, re.I))

        # ONE unit decision, and BOTH the mode and the bucket labels follow it
        # (#3663). It used to convert only the mode: Los Angeles served
        # `unit: "F"` and `mode: 91.4` over a ladder still labelled
        # "27°C or below" … "37°C or higher", which is not merely mislabelled —
        # a reader cannot tell which scale the modal 46% belongs to. Deciding
        # here and converting in one place is the point; a second pass over the
        # labels further down is a pass that can be skipped again.
        needs_conversion = (
            expected_unit == "F" and data_is_celsius and not data_is_fahrenheit
        ) or (expected_unit == "C" and data_is_fahrenheit and not data_is_celsius)

        # Heuristic fallback: if no unit marker in labels and value is
        # implausibly low for Fahrenheit (< 40 in a warm US city in spring/summer),
        # likely Celsius data
        if (
            expected_unit == "F"
            and not data_is_celsius
            and not data_is_fahrenheit
            and mode_val is not None
            and mode_val < 40
            and city_id in ("la", "miami", "phoenix", "houston", "dallas", "austin", "san_antonio")
        ):
            needs_conversion = True

        if needs_conversion:
            if mode_val is not None:
                mode_val = _convert_temp_value(mode_val, expected_unit)
            # Labels carrying no degree marker at all (the heuristic branch
            # above) are left alone: with no marker there is nothing asserting
            # a scale to contradict, and rewriting free text on a guess is how
            # a non-temperature number gets converted.
            converted = [_convert_temp_label(d["label"], expected_unit) for d in dist]

            # Then read the ladder in whole degrees (#7489). Converting a
            # whole-Celsius ladder gives 1.8° steps, so the exact numbers ran
            # "66.2°F · 68°F · 69.8°F … 84.2°F or higher" across the card — a
            # precision the market never claimed, unlike every natively-°F city
            # on the same page ("59°F or below", "60-61°F"), and two characters
            # per rung wider, which clipped the last one off the edge.
            #
            # Rounded HERE and not in the converter because safety is a property
            # of the whole ladder, not of one label: at a 1°F step a conversion
            # to °C lands rungs 0.56° apart and rounding would print two of them
            # identically, silently merging two buckets. So round only while
            # every rung stays distinct, and otherwise keep the exact numbers —
            # an ugly axis is a far smaller defect than two buckets wearing one
            # label.
            rounded = [_round_temp_bounds(label) for label in converted]
            if len(set(rounded)) == len(rounded):
                converted = rounded

            for d, label in zip(dist, converted):
                d["label"] = label

        unit = expected_unit

        # Collect sources from all markets for this city
        for m in mkts:
            sources.add(_market_source(m))

        day = _temperature_day(chosen)
        cities.append({
            "id": city_id,
            "name": info["name"],
            "region": info["region"],
            "preferredX": info["x"],
            "preferredY": info["y"],
            "x": info["x"],
            "y": info["y"],
            "srcs": sorted(s for s in sources if s),
            # The venue whose ladder this card draws (#9260). `srcs` is every
            # venue quoting the city, sorted, so its first entry is not it.
            "src": _market_source(chosen) or None,
            "marketId": chosen.id,
            # The day this city's ladder is about, `YYYY-MM-DD`, or None.
            # The map labels its date from this and nothing else (#8046).
            "iso": day.isoformat() if day else None,
            "high": {
                "unit": unit,
                "mode": mode_val,
                "dist": dist,
            },
        })

    return cities


async def _squeeze_like_the_market_page(
    db: AsyncSession, market: FuturesMarket, dist: list[dict]
) -> None:
    """Print each city ladder on the scale its own market page prints (#8046).

    WHAT A READER SAW, 2026-09-28 00:3xZ. The Houston panel read "90-91°F 46%";
    its "View probability timeline →" link — the only link on the card — opened
    `/futures/62721461`, which answered the same bucket 39%. The ladder summed to
    116.9%; the page summed to 100.0%. Six of 48 cities disagreed that way
    (Houston, Miami, Toronto, Seattle, Phoenix, Taipei), every one on a page
    summing to exactly 1.000.

    The page runs `normalize_display_probs` (the #23 squeeze) and this card never
    did. Same helper, same arguments, same gate — so the squeeze fires on the card
    exactly when it fires on the page, and a coherent 1.02 ladder the page prints
    raw stays raw here too. Not a fork of its thresholds.

    ``field_complete`` is asked of `_page_withheld_outcome_ids`, the refusal a
    reader meets on the market's own page (#7103: a withheld leg turns the squeeze
    OFF there). This card still draws every bucket's bar, so it only borrows the
    GATE — it does not null the legs. If the refusal read raises, the ladder keeps
    its raw prices: one board's error never takes the map down (gotcha #42), and
    raw is what this card served before.

    `mode` is untouched on purpose: it is an argmax over the raw prices, and one
    divisor never moves an argmax.
    """
    from app.routes.league_futures import _page_withheld_outcome_ids
    from app.utils.outcome_display import normalize_display_probs

    try:
        withheld = await _page_withheld_outcome_ids(db, market)
    except Exception:
        logger.warning(
            "weather cities: withheld read failed for market %s — ladder stays raw",
            getattr(market, "id", None),
            exc_info=True,
        )
        return
    venue_exclusive = getattr(market, "mutually_exclusive", None) is True
    raw_outcomes = list(getattr(market, "outcomes", None) or [])
    has_blank_outcome = any(
        not (getattr(o, "name", None) or "").strip() for o in raw_outcomes
    ) or any(not (d.get("label") or "").strip() for d in dist)
    raw_mass = sum(float(d.get("probability") or 0) for d in dist)
    field_complete = (
        not withheld
        and not has_blank_outcome
        and raw_mass + 1e-9 >= SPECIALTY_FIELD_MASS_MIN
    )
    if (
        venue_exclusive
        and field_complete
        and normalize_display_probs(
            dist,
            mutually_exclusive=True,
            field_complete=field_complete,
        )
    ):
        for d in dist:
            d["prob"] = round(float(d["probability"] or 0) * 100)


# A bucket's temperatures, with the degree marker that says which scale they
# are on. The span form is matched first so "60-65°F" converts as one bound
# pair rather than as a loose number followed by a marked one.
_TEMP_SPAN_RE = re.compile(
    r"(-?\d+(?:\.\d+)?)(\s*[-–]\s*)(-?\d+(?:\.\d+)?)\s*°([CF])", re.I
)
_TEMP_POINT_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*°([CF])", re.I)


def _convert_temp_value(value: float, to_unit: str) -> float:
    """Convert a temperature into `to_unit`, rounded the way `mode` is."""
    if to_unit == "F":
        return round(value * 9 / 5 + 32, 1)
    return round((value - 32) * 5 / 9, 1)


def _format_temp(value: float) -> str:
    """One decimal, and no trailing '.0' — 91.4 stays 91.4, 32.0 reads 32."""
    rounded = round(value, 1)
    return str(int(rounded)) if rounded == int(rounded) else str(rounded)


def _convert_temp_label(label: str, to_unit: str) -> str:
    """Rewrite every marked temperature in `label` into `to_unit`.

    Only the numbers are converted and only where the label itself says which
    scale they are on; everything else survives byte for byte. That is
    deliberate — the bound words are the contract. "27°C or below" is an OPEN
    tail, and a converter that emitted "80.6°F" alone would move the 0.2% from
    "everything at or under 27°C" to a single point. Likewise "60-65°F" must
    stay a pair, not collapse to one bound.

    A temperature already in `to_unit` is returned untouched, which also makes
    this safe to run twice over a span the point pattern sees again.
    """

    def _span(m: re.Match) -> str:
        low, separator, high, unit = m.group(1), m.group(2), m.group(3), m.group(4).upper()
        if unit == to_unit:
            return m.group(0)
        low_conv = _format_temp(_convert_temp_value(float(low), to_unit))
        high_conv = _format_temp(_convert_temp_value(float(high), to_unit))
        return f"{low_conv}{separator}{high_conv}°{to_unit}"

    def _point(m: re.Match) -> str:
        value, unit = m.group(1), m.group(2).upper()
        if unit == to_unit:
            return m.group(0)
        return f"{_format_temp(_convert_temp_value(float(value), to_unit))}°{to_unit}"

    return _TEMP_POINT_RE.sub(_point, _TEMP_SPAN_RE.sub(_span, label))


def _round_temp_bounds(label: str) -> str:
    """Rewrite every marked temperature in `label` to a whole degree.

    A bound is a threshold a reader compares themself against, not a
    measurement, so it reads the way the natively-Fahrenheit ladders on the
    same page already read. `_format_temp`'s decimal is what a CONVERTED
    ladder inherits from the arithmetic — 19°C is exactly 66.2°F — and it is
    an artefact of the conversion, never something a venue published (#7489).

    Everything that is not a marked number survives byte for byte, so the
    bound words that carry the contract ("or below", "or higher") and the span
    separators are untouched, for the same reason `_convert_temp_label` leaves
    them alone.

    ⚠️ Rounding RESTATES a bound: "19°C or below" becomes "66°F or below", not
    "66.2°F or below". That is the deliberate trade, and it is only sound while
    the rungs stay distinct — which is the caller's check, not this function's,
    because it needs the whole ladder to make it.
    """

    def _span(m: re.Match) -> str:
        low, separator, high, unit = m.group(1), m.group(2), m.group(3), m.group(4).upper()
        return f"{round(float(low))}{separator}{round(float(high))}°{unit}"

    def _point(m: re.Match) -> str:
        return f"{round(float(m.group(1)))}°{m.group(2).upper()}"

    return _TEMP_POINT_RE.sub(_point, _TEMP_SPAN_RE.sub(_span, label))


def _extract_sort_temp(label: str) -> float:
    """Extract a numeric temperature for sorting outcome buckets low→high.

    'or below' / '<' labels get a low sort key; 'or above' / '+' get a high one.
    """
    if re.search(r"or below|or lower|<", label, re.I):
        m = re.search(r"(\d+(?:\.\d+)?)", label)
        return float(m.group(1)) - 100 if m else -999
    if re.search(r"or above|or higher|\+|≥", label, re.I):
        m = re.search(r"(\d+(?:\.\d+)?)", label)
        return float(m.group(1)) + 100 if m else 999
    m = re.search(r"(\d+(?:\.\d+)?)", label)
    return float(m.group(1)) if m else 0


def _extract_mode_value(label: str) -> float | None:
    """Extract a numeric temperature from an outcome label.

    Handles patterns like:
    - "50-55°F" -> 52.5
    - "<45°F" -> 45.0
    - ">=70°F" -> 70.0
    - "55°F or higher" -> 55.0
    """
    # Range pattern: "50-55"
    m = re.search(r"(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)", label)
    if m:
        return (float(m.group(1)) + float(m.group(2))) / 2

    # Single number
    m = re.search(r"(\d+(?:\.\d+)?)", label)
    if m:
        return float(m.group(1))

    return None


# ============================================================================
# 3. Rain data
# ============================================================================

@router.get("/rain")
async def get_rain_cached(db: AsyncSession = Depends(get_db)):
    """Return rain forecast data (Redis-cached, precomputed hourly)."""
    cached = await _read_weather_cache("rain")
    if cached is not None:
        return cached
    return await get_rain(db)


async def get_rain(db: AsyncSession):
    """Build rain forecast response from database."""
    # --- Daily NYC rain ---
    # Two stored shapes answer "will it rain in NYC tomorrow", and the card has
    # to read both (ux/1076, CERT-1855):
    #
    #   legacy  KXRAINNYC-*   one binary market per day, "Will it rain in NYC
    #                         on Sep 6, 2026?", outcomes Yes/No. Zero open at
    #                         the venue today — the series is dormant, not
    #                         removed, so the clause stays.
    #   live    KXRAIN-*      ONE market per day, "Where will it rain on Sep 6,
    #                         2026?", carrying 22 CITY outcomes (New York City,
    #                         Chicago, Miami …). This is the shape the venue
    #                         actually lists now.
    #
    # `KXRAIN-%` matches the daily series and nothing else: the literal hyphen
    # excludes KXRAINWKND-* and every monthly KXRAIN*M-*, which are different
    # questions and belong to other cards.
    daily_query = _open_weather_query().where(
        or_(
            FuturesMarket.name.ilike("Will it rain in NYC on%"),
            FuturesMarket.external_id.like("KXRAIN-%"),
        )
    ).order_by(FuturesMarket.resolution_date.asc())

    daily_result = await db.execute(daily_query)
    daily_markets: list[FuturesMarket] = list(daily_result.scalars().all())

    daily_rain = []
    seen_days: set = set()
    for m in daily_markets:
        if not m.resolution_date:
            continue
        raw = _nyc_rain_probability_raw(m)
        # Read through the named helper rather than rounding here, so the tile's
        # integer has exactly one definition (#6616).
        prob = _nyc_rain_probability(m)
        # None means we hold no NYC price for that day. The card must skip it.
        # This is ux/1075's rule one level down: the multi-city event can be
        # priced overall while NYC specifically is not, and the fallback that
        # used to cover that gap returned the WETTEST CITY's number under an
        # NYC label — the event leader, not New York.
        if prob is None:
            continue
        day_key = _rain_day(m)
        # `resolution_date` is when Kalshi SETTLES the question — 08:00Z, which
        # is 4am ET the morning AFTER the day being priced. Labelling the row
        # with it printed every probability one day late: Sep 5's 8% appeared
        # under "Sep 6" (ux/1078, #3219). Gotcha #14 in its original form — the
        # true day is ticker-derived, so `_rain_day` reads the market's own key
        # and falls back to the day named in the market's TITLE when that fails.
        # It never reads `resolution_date`: that column is the bug, so it is not
        # available as a fallback. A row we cannot date is dropped instead.
        if day_key is None:
            continue
        # A day can be answered by both shapes if the legacy series ever wakes
        # up. One row per day; the first writer wins and the ordering above is
        # by resolution_date, so the pair is adjacent and the choice is stable.
        if day_key in seen_days:
            continue
        seen_days.add(day_key)
        daily_rain.append({
            "day": day_key.strftime("%a"),
            "date": day_key.strftime("%b %d").replace(" 0", " "),
            # The machine-readable twin of `date`. The card used to decide which
            # tile says "Today" by array index, which calls tomorrow "Today" the
            # moment today's question closes. It can only be answered against a
            # clock, so the clock needs a date to compare with.
            "iso": day_key.isoformat(),
            "prob": prob,
            # The raw twin of `prob` (#6616), and the value the icon is chosen
            # from — a 99.5¢ day is not an umbrella day.
            "probability": raw,
            "icon": _rain_icon(raw),
            "market_id": getattr(m, "id", None),
        })

    # --- Monthly city rain ---
    monthly_query = _open_weather_query().where(
        FuturesMarket.name.ilike("Rain in% in %"),
    )
    monthly_result = await db.execute(monthly_query)
    monthly_markets: list[FuturesMarket] = list(monthly_result.scalars().all())

    city_best = _monthly_city_best(monthly_markets)

    monthly_rain = []
    for city_name, (_, m, period) in city_best.items():
        yes_outcome = _get_yes_outcome(m)
        raw = _get_yes_probability_raw(m)
        prob = _get_yes_probability(m)
        settled = _get_yes_settled(m)
        delta = 0
        if (
            not settled
            and yes_outcome is not None
            and yes_outcome.probability_change_24h is not None
        ):
            delta = round(float(yes_outcome.probability_change_24h) * 100)

        monthly_rain.append({
            "city": city_name,
            "period": period,
            "prob": prob,
            # The raw twin of `prob` (#6616). This card is where the defect was
            # loudest: Miami, Seattle, NYC and Houston all store 0.995000 on an
            # OPEN "Above 1 inch" market and all four printed a flat 100%.
            "probability": raw,
            "settled": settled,
            "src": _market_source(m) or None,
            "delta24h": delta,
            "market_id": getattr(m, "id", None),
        })

    monthly_rain.sort(key=lambda x: x["prob"], reverse=True)

    return {
        "daily": daily_rain,
        "monthly": monthly_rain,
    }


#: "Rain in <city> in <Mon YYYY>?" — Kalshi's monthly city-rain title. The city
#: capture is non-greedy so "Rain in Los Angeles in Sep 2026?" keeps the whole
#: city name and stops at the month, not at the first " in ".
_MONTHLY_CITY_RE = re.compile(r"^\s*Rain in (.+?) in ([A-Za-z]+ \d{4})\??\s*$", re.I)


def _clean_monthly_city_name(raw_city: str) -> str:
    cleaned = re.sub(r"\s+", " ", (raw_city or "").strip()).rstrip("?.!,")
    if re.fullmatch(r"washington,\s*d\.?c\.?", cleaned, re.I):
        return "Washington DC"
    return cleaned


_MONTHLY_FALLBACK_CITY_RE = re.compile(r"^\s*Rain in (.+?) in (.+?)\??\s*$", re.I)


def _monthly_city_best(markets) -> dict:
    """One monthly rain market per city: the NEAREST unresolved month.

    Returns ``{city: (resolution_date, market, period)}``.

    This kept the LATEST resolution date until ux/1082 (#3143). Kalshi opens
    several months of a city's rain market at once — NYC currently carries Sep,
    Oct, Nov and Dec 2026 — so "latest" meant a card titled "Monthly rainfall"
    answered for DECEMBER while September was the month being rained in. The
    month a reader cares about is the next one to settle, not the last.

    #3143 was filed LATENT and is not latent any more, which is why it moves
    here rather than waiting: it could only ever be seen once the markets
    underneath carried prices, and #3250 — the ingest half shipped alongside
    this — is exactly what makes them do that. Fixing the ingest without this
    would have put December on the live card the same afternoon, so the two are
    one change.

    `_open_weather_query()` has already dropped every market whose
    resolution_date is in the past, so every candidate here is unresolved and
    "nearest" is simply the minimum. A row with no resolution_date cannot be
    compared and wins only if its city has nothing else — the same rule the old
    code applied at the other end of the ordering, kept when the ordering
    flipped.

    The period ("Sep 2026") is carried through rather than derived from the
    clock: a city whose current month has already settled legitimately shows
    its next one, and the card has to say which month it is answering for.

    Extracted so its guard drives this expression instead of rebuilding it —
    a test that reconstructs a production judgement is only accidentally
    testing production (`stripped_market_series`, CERT-1893).
    """
    by_key: dict[str, tuple[str, tuple]] = {}  # lower_city -> (display_city, (res_date, market, period))
    for m in markets:
        raw_name = m.name or ""
        if _rain_day(m) is not None:
            continue
        city_match = _MONTHLY_CITY_RE.search(raw_name)
        if city_match:
            city_name = _clean_monthly_city_name(city_match.group(1))
            period: Optional[str] = city_match.group(2).strip()
        else:
            # #12093: single-day rain markets ("Rain in Austin on Feb 14, 2027?",
            # "Rain in Indianapolis on Nov 27, 2026?") have no second " in "
            # clause and matched `ilike("Rain in%in%")` only because the city
            # name contains "in". Exclude them while preserving `period=None`
            # when a genuine `Rain in <place> in <qualifier>` title carries no month.
            fb_match = _MONTHLY_FALLBACK_CITY_RE.search(raw_name)
            if not fb_match:
                continue
            city_name = _clean_monthly_city_name(fb_match.group(1))
            period = None
        if not city_name:
            continue
        city_key = city_name.lower()
        res_date = m.resolution_date
        existing_entry = by_key.get(city_key)
        existing = existing_entry[1] if existing_entry else None
        if not existing or (res_date and (not existing[0] or res_date < existing[0])):
            by_key[city_key] = (city_name, (res_date, m, period))
    return {display_city: payload for display_city, payload in by_key.values()}


#: The date Kalshi puts at the end of a daily rain ticker: `KXRAIN-26SEP06`,
#: legacy `KXRAINNYC-26SEP06`. Two-digit year, three-letter month, day.
_TICKER_DAY_RE = re.compile(r"-(\d{2})([A-Z]{3})(\d{2})$")
#: The same day written out in the market's name, for either stored shape:
#: "Where will it rain on Sep 6, 2026?" / "Will it rain in NYC on Sep 6, 2026?"
_NAME_DAY_RE = re.compile(r"\bon\s+([A-Za-z]{3})[a-z]*\s+(\d{1,2}),\s*(\d{4})")
_MONTH_ABBR = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}


def _rain_day(market: FuturesMarket) -> Optional[date]:
    """The day a daily rain market is ABOUT, or None if we cannot tell.

    Never `resolution_date`. Kalshi settles a daily rain question at 08:00Z —
    4am ET on the morning AFTER the day it prices — so the settlement column is
    reliably one day late, and reading the label off it printed Sep 5's rain
    chance under "Sep 6" on the live card (#3219). Gotcha #14: the trustworthy
    day is the one in the ticker.

    Returning None drops the row. That is deliberate and it follows this page's
    own rule (ux/1075): a card would rather say nothing than say something
    confident and wrong, and a probability under the wrong date is exactly that.
    """
    ticker = (market.external_id or "").upper()
    m = _TICKER_DAY_RE.search(ticker)
    if m:
        month = _MONTH_ABBR.get(m.group(2))
        if month:
            try:
                return date(2000 + int(m.group(1)), month, int(m.group(3)))
            except ValueError:
                # A real ticker cannot say FEB 30, but a typo upstream can, and
                # a 500 on the weather page is a worse answer than one fewer row.
                pass

    # Second reading, so a ticker rename does not silently empty the card.
    name_match = _NAME_DAY_RE.search(market.name or "")
    if name_match:
        month = _MONTH_ABBR.get(name_match.group(1).upper())
        if month:
            try:
                return date(int(name_match.group(3)), month, int(name_match.group(2)))
            except ValueError:
                pass

    return None


#: Polymarket names its temperature day without a year:
#: "Highest temperature in Tokyo on September 29?".
_NAME_DAY_NO_YEAR_RE = re.compile(r"\bon\s+([A-Za-z]{3})[a-z]*\s+(\d{1,2})\b(?!,\s*\d{4})")


def _temperature_day(market: FuturesMarket) -> Optional[date]:
    """The day a city's high-temperature market is ABOUT, or None (#8046 Half B).

    Same readings as `_rain_day` (ticker first, then a dated name), plus the
    year-less Polymarket name, whose year is taken from the market's own
    `resolution_date` — the one within half a year of it, so a December
    question settling in January keeps its year. Never the reader's clock:
    the map used to print `new Date() + 1` over 48 pins spread across three
    different days.
    """
    day = _rain_day(market)
    if day is not None:
        return day
    m = _NAME_DAY_NO_YEAR_RE.search(market.name or "")
    if not m or market.resolution_date is None:
        return None
    month = _MONTH_ABBR.get(m.group(1).upper())
    if not month:
        return None
    anchor = market.resolution_date.date()
    candidates = []
    for year in (anchor.year - 1, anchor.year, anchor.year + 1):
        try:
            candidates.append(date(year, month, int(m.group(2))))
        except ValueError:
            continue
    if not candidates:
        return None
    return min(candidates, key=lambda d: abs((d - anchor).days))


#: The venue's own key for the New York City leg of a daily KXRAIN event
#: (`KXRAIN-26SEP06-NYC`). Preferred over the outcome's display name, which is
#: prose and can be re-worded upstream without notice.
_NYC_OUTCOME_SUFFIX = "-NYC"
#: Fallback identity, and the name Kalshi ships today.
_NYC_OUTCOME_NAMES = {"new york city", "new york", "nyc"}


def _is_daily_rain_market(market: FuturesMarket) -> bool:
    """Is this the question the page's headline asks — rain, on a named DAY?

    The same two shapes ``get_rain``'s daily query accepts and no others, so
    "the daily rain question" has exactly one definition on this page. The
    literal hyphen in ``KXRAIN-`` is load-bearing: it excludes the weekend
    series (``KXRAINWKND-26SEP05``, "Where will it rain this weekend (Sep 5 -
    Sep 6)?") and every monthly one (``KXRAINNYCM-26SEP``, "Rain in NYC in Sep
    2026?"). Both are about rain; neither is about tomorrow.
    """
    return (
        (market.external_id or "").startswith("KXRAIN-")
        or (market.name or "").strip().lower().startswith("will it rain in nyc on")
    )


def _nyc_rain_outcome(market: FuturesMarket):
    """The leg of a daily rain market that is New York's, or None.

    Returning None rather than an outcome is the whole point. A daily KXRAIN
    event carries 22 cities, so there is always SOME probability to report —
    and reporting it under an NYC label is how "will it rain in New York?"
    came to be answered with Chicago's forecast. If NYC is not in the event,
    the honest answer is no row at all.

    An outcome carrying no price is still returned; callers decide what an
    unpriced leg means for them (``_nyc_rain_probability`` drops the row,
    ``_card_outcome`` falls back to the leader and lets the card name it).
    """
    is_multi_city = (market.external_id or "").startswith("KXRAIN-")
    if not is_multi_city:
        # Legacy binary market: the Yes leg is NYC's answer by construction.
        for o in market.outcomes:
            if o.name and o.name.lower() in ("yes", "y"):
                return o
        return None

    for o in market.outcomes:
        ext = (o.external_id or "").upper()
        name = (o.name or "").strip().lower()
        if ext.endswith(_NYC_OUTCOME_SUFFIX) or name in _NYC_OUTCOME_NAMES:
            return o
    return None


def _nyc_rain_probability_raw(market: FuturesMarket) -> Optional[float]:
    """NYC's chance of rain, 0-1, or None if we hold no price for it.

    The unrounded twin of ``_nyc_rain_probability`` — see
    ``_highest_probability`` (#6616). None keeps its meaning exactly: absence,
    never a zero.
    """
    outcome = _nyc_rain_outcome(market)
    if outcome is None or outcome.current_probability is None:
        return None
    return float(outcome.current_probability)


def _nyc_rain_probability(market: FuturesMarket) -> Optional[int]:
    """NYC's chance of rain from either stored shape, or None if we hold none.

    None means "we hold no NYC price for this day" and the caller drops the
    row — an unpriced leg is an absence, never a zero, and never an excuse to
    print another city's number under an NYC label (ux/1075, ux/1076).
    """
    raw = _nyc_rain_probability_raw(market)
    if raw is None:
        return None
    return round(raw * 100)


def _get_yes_outcome(market: FuturesMarket):
    """The outcome behind ``_get_yes_probability_raw``.

    Kalshi monthly city-rain markets (``KXRAINAUSM-26NOV``) are multi-rung
    cumulative ladders (``Above 1 inch``, ``Above 2 inches``, ...), and the
    monthly rainfall card explicitly promises ``"Above 1 inch of rain"``. Select
    the ``Above 1 inch`` rung explicitly before falling back to binary ``Yes``
    or ``_leader_outcome``.
    """
    outcomes = list(market.outcomes or [])
    for o in outcomes:
        label = (o.name or "").strip().lower()
        if label in ("above 1 inch", "above 1 inches", "above 1.0 inch", "above 1.0 inches"):
            return o
    for o in outcomes:
        if o.name and o.name.lower() in ("yes", "y"):
            return o
    return _leader_outcome(market)


def _get_yes_settled(market: FuturesMarket) -> bool:
    """Has the outcome behind ``_get_yes_probability_raw`` been settled won (#12093)?"""
    return _outcome_settled_won(_get_yes_outcome(market))


def _get_yes_probability_raw(market: FuturesMarket) -> float:
    """The 'Above 1 inch' / 'Yes' probability of a monthly rain market, 0-1.

    The unrounded twin of ``_get_yes_probability`` — see
    ``_highest_probability`` (#6616). This is the scan behind the monthly
    rainfall card, where four cities quoted at ``0.995`` printed ``100%``.
    """
    outcome = _get_yes_outcome(market)
    if outcome is not None and outcome.current_probability is not None:
        return float(outcome.current_probability)
    return _highest_probability(market)


def _get_yes_probability(market: FuturesMarket) -> int:
    """Extract the 'Yes' outcome probability from a binary market.

    For binary markets (will it rain?), return the Yes probability.
    Falls back to highest probability outcome if no 'Yes' found.
    """
    return round(_get_yes_probability_raw(market) * 100)


# ============================================================================
# 4. Natural events
# ============================================================================

@router.get("/events")
async def get_events_cached(db: AsyncSession = Depends(get_db)):
    """Return natural event markets (Redis-cached, precomputed hourly)."""
    cached = await _read_weather_cache("events")
    if cached is not None:
        return cached
    return await get_events(db)


async def get_events(db: AsyncSession, now: datetime | None = None):
    """Build natural events response from database."""
    now = now or datetime.now(timezone.utc)
    query = _open_weather_query().where(
        or_(
            FuturesMarket.name.ilike("%hurricane%"),
            FuturesMarket.name.ilike("%earthquake%"),
            FuturesMarket.name.ilike("%quake%"),
            FuturesMarket.name.ilike("%tornado%"),
        )
    )
    result = await db.execute(query)
    markets: list[FuturesMarket] = list(result.scalars().all())

    # Collapse Polymarket sub-markets sharing a group_id (BR62 / #487).
    markets = group_markets_by_group_id(markets)

    groups: dict[str, list] = {
        "hurricane": [],
        "earthquake": [],
        "tornadoes": [],
    }

    for m in markets:
        # #10331: a question whose title period is over ("by September 30",
        # "in September 2026") is not an open forecast, even while the venue
        # has yet to grade it and resolution_date keeps it in the query. The
        # same rule /featured applies (#883 L2-56); printing it here read
        # "<1%" and "95%" as live odds on a closed window.
        if is_title_implied_stale(
            m.name, m.llm_sport_category, now, resolution_date=m.resolution_date
        ):
            continue
        item = {
            "q": m.name,
            "prob": _card_prob(m),
            # The raw twin of `prob` (#6616). "Hurricane Marie category?" and
            # "Number of tornadoes in Sep 2026?" both print 100% here over open,
            # tradeable books.
            "probability": _card_probability(m),
            "settled": _card_outcome_settled(m),
            # The sharpest instance of the defect on the whole page: "Hurricane
            # Marie category? — 95%" is 95% of "Category 4 or above", and
            # Category 4 and Category 5 are not the same forecast.
            "leader": _leader_outcome_name(m),
            "src": _market_source(m) or None,
            "closes": _format_closes(m.resolution_date),
            # The row's own market (#9478), the same id /featured serves, so a
            # tap opens /futures/{market_id} instead of going nowhere.
            "market_id": m.id,
            "_res_date": m.resolution_date,
        }
        name = m.name
        if _HURRICANE_RE.search(name):
            groups["hurricane"].append(item)
        elif _EARTHQUAKE_RE.search(name):
            groups["earthquake"].append(item)
        elif _TORNADO_RE.search(name):
            groups["tornadoes"].append(item)

    # Sort: tornadoes chronologically, others by probability
    groups["tornadoes"].sort(key=lambda x: x.get("_res_date") or datetime.max)
    groups["hurricane"].sort(key=lambda x: x["prob"], reverse=True)
    groups["earthquake"].sort(key=lambda x: x["prob"], reverse=True)

    # Remove internal sort key
    for group in groups.values():
        for item in group:
            item.pop("_res_date", None)

    return clean_served_questions(groups)


# ============================================================================
# 5. Climate dashboard
# ============================================================================

@router.get("/climate")
async def get_climate_cached(db: AsyncSession = Depends(get_db)):
    """Return climate markets (Redis-cached, precomputed hourly)."""
    cached = await _read_weather_cache("climate")
    if cached is not None:
        return cached
    return await get_climate(db)


async def get_climate(db: AsyncSession):
    """Build climate response from database."""
    now = datetime.now(timezone.utc)
    from dateutil.relativedelta import relativedelta
    six_months_out = now + relativedelta(months=6)

    query = _open_weather_query().where(
        or_(
            # Long resolution date
            FuturesMarket.resolution_date >= six_months_out,
            # Or climate keywords regardless of date
            FuturesMarket.name.ilike("%hottest%"),
            FuturesMarket.name.ilike("%climate%"),
            FuturesMarket.name.ilike("%CO2%"),
            FuturesMarket.name.ilike("%EV %"),
            FuturesMarket.name.ilike("%2030%"),
            FuturesMarket.name.ilike("%2050%"),
        )
    )
    result = await db.execute(query)
    markets: list[FuturesMarket] = list(result.scalars().all())

    # Collapse Polymarket sub-markets sharing a group_id (BR62 / #487).
    markets = group_markets_by_group_id(markets)

    _EXCLUDE_RE = re.compile(
        r"\b(?:Ifo|temperature|rain |snow |daily"
        r"|pandemic|virus|outbreak|bird\s*flu|h5n1|disease|epidemic"
        r"|infection|covid|monkeypox|ebola|cholera|plague|influenza"
        r"|mpox|tuberculosis|malaria|dengue|zika)\b",
        re.I,
    )

    seen_names: set[str] = set()
    items = []
    for m in markets:
        if not m.outcomes:
            continue
        if _EXCLUDE_RE.search(m.name):
            continue
        # Owned by another card on the same page (#6983): the California
        # 8.0 quake printed 14% under Seismic activity AND under climate's
        # "This year"; "Will a supervolcano erupt before 2050?" under 2050
        # AND on Wild Cards. Earthquakes aren't climate; each renders once.
        if _EARTHQUAKE_RE.search(m.name) or _WILDCARD_RE.search(m.name):
            continue
        dedup_key = m.name.lower().strip()
        if dedup_key in seen_names:
            continue
        seen_names.add(dedup_key)
        scale = _classify_scale(m, now)
        items.append({
            "q": m.name,
            "prob": _card_prob(m),
            # The raw twin of `prob` (#6616).
            "probability": _card_probability(m),
            # Which outcome `prob` prices (#9289). The climate card was the one
            # /weather card still printing a bare number: "EV market share in
            # 2030? — 84%" is 84% of "Above 10%", and "How low will Lake Powell
            # drop? — 70%" names no level at all. Same field, same rule as the
            # events, wildcards and hero cards; None when the question answers
            # itself.
            "leader": _leader_outcome_name(m),
            "src": _market_source(m) or None,
            "closes": _format_closes(m.resolution_date),
            # See get_events (#9478).
            "market_id": m.id,
            "scale": scale,
            "_res_date": (
                m.resolution_date.replace(tzinfo=timezone.utc)
                if m.resolution_date and m.resolution_date.tzinfo is None
                else m.resolution_date
            ),
        })

    # Horizon first, then soonest-resolving first. The key was `closes`, the
    # "Fri, Apr 16" display string, so every column sorted by weekday name
    # (Fri, Mon, Thu, Tue, Wed) and a 2028 market sat above eight that settle
    # before it (#6983). Undated rows go last.
    scale_order = {"2026": 0, "2030": 1, "2050": 2}
    items.sort(key=lambda x: (
        scale_order.get(x["scale"], 99),
        x["_res_date"] is None,
        x["_res_date"] or now,
    ))
    for item in items:
        item.pop("_res_date", None)

    return clean_served_questions(items)


# The first column reads "2026 · Next 12 months"; a market settling later
# than this has not earned it (#6983).
_CLIMATE_NEAR_HORIZON_DAYS = 365


def _classify_scale(market: FuturesMarket, now: datetime) -> str:
    """Classify a climate market into a time scale bucket.

    "2026" is a HORIZON, not a fallthrough: it holds only markets settling
    within a year of ``now``. It used to take everything that was neither
    2030 nor 2050, so "...earthquake in California before 2028?" (resolves
    2028-12-31) was printed under "This year" (#6983). A market due later
    than a year out but before 2030 settles by the end of the decade.
    """
    name = market.name
    if re.search(r"\b2050\b", name):
        return "2050"
    if re.search(r"\b20(?:3[0-9]|40)\b", name):
        return "2030"
    # Check resolution date
    if market.resolution_date:
        year = market.resolution_date.year
        if year >= 2050:
            return "2050"
        if year >= 2030:
            return "2030"
        res = market.resolution_date
        if res.tzinfo is None:
            res = res.replace(tzinfo=timezone.utc)
        if res > now + timedelta(days=_CLIMATE_NEAR_HORIZON_DAYS):
            return "2030"
    return "2026"


# ============================================================================
# 6. Wildcards
# ============================================================================

@router.get("/wildcards")
async def get_wildcards_cached(db: AsyncSession = Depends(get_db)):
    """Return wildcard weather markets (Redis-cached, precomputed hourly)."""
    cached = await _read_weather_cache("wildcards")
    if cached is not None:
        return cached
    return await get_wildcards(db)


async def get_wildcards(db: AsyncSession):
    """Build wildcards response from database."""
    query = _open_weather_query().where(
        or_(
            *(FuturesMarket.name.ilike(f"%{term}%") for term in _WILDCARD_TERMS)
        )
    )
    result = await db.execute(query)
    markets: list[FuturesMarket] = list(result.scalars().all())

    # Collapse Polymarket sub-markets sharing a group_id (BR62 / #487).
    markets = group_markets_by_group_id(markets)

    histories = await _leader_histories(db, [m for m in markets if m.outcomes])

    items = []
    for m in markets:
        if not m.outcomes:
            continue
        items.append({
            "q": m.name,
            "prob": _card_prob(m),
            # The raw twin of `prob` (#6616). This card REFUTED ITSELF inside one
            # payload object: "Lowest daily Arctic sea ice extent in summer 2026"
            # served `prob: 100` beside its own `history` of 99.5s, because the
            # sparkline keeps a decimal (`round(p * 100, 1)` below) and the
            # headline did not. One market, one price, two renderings.
            "probability": _card_probability(m),
            # See the hero's: real captures only, empty when there are too few.
            "history": histories.get(m.id, []),
            # Same defect as the hero's, on the same page: "Min Arctic sea ice
            # extent this summer?" led with a bare 16% off a seven-way ladder
            # whose top four sit within 1.2 points of each other.
            "leader": _leader_outcome_name(m),
            "src": _market_source(m) or None,
            "closes": _format_closes(m.resolution_date),
            # Membership above is a substring match; `_derive_tag` is
            # word-bounded, so "supervolcano" got in and was labelled
            # "Weather" beside its siblings (#3134). This row's framing is
            # the route's, not a title guess.
            "tag": "Wild card",
            # See get_events (#9478).
            "market_id": m.id,
        })

    items.sort(key=lambda x: x["prob"], reverse=True)
    return clean_served_questions(items)

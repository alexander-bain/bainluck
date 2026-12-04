"""#14605 — Resolve league ``sport_key`` for football & basketball futures when established.

Open sports futures from Kalshi and Polymarket rarely populate
``FuturesMarket.sport_id`` on ingest; most carry only ``llm_sport_category``
(``"basketball"``, ``"football"``) and optionally ``llm_league`` or a venue id.
For split-league sports (NFL / College Football, NBA / College Basketball),
leaving ``sport`` empty on Discover prevents per-league Hide, More, and Less
(#14346) from reaching the card.

Resolution uses ONLY established market evidence and NEVER guesses from team
nicknames alone:
1. Existing ``sport_key`` (``market.sport.key``) is always kept.
2. Explicit title conflict guard: if the title names multiple leagues of the
   same sport (e.g. ``"NBA or NCAA"``, ``"NFL and College Football"``), return ``None``.
3. Venue series / event id / slug via :func:`market_league_sport_key`.
4. Stored ``llm_league`` (e.g. ``"NBA"``, ``"NFL"``, ``"NCAAB"``, ``"NCAAF"``).
5. Unambiguous single league signal in ``name`` compatible with ``llm_sport_category``.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.utils.market_team_sport import market_event_slug, market_league_sport_key

_FOOTBALL_KEYS = frozenset({"americanfootball_nfl", "americanfootball_ncaaf"})
_BASKETBALL_KEYS = frozenset(
    {
        "basketball_nba",
        "basketball_wnba",
        "basketball_ncaab",
        "basketball_wncaab",
    }
)
_SUPPORTED_KEYS = _FOOTBALL_KEYS | _BASKETBALL_KEYS

_LLM_LEAGUE_TO_SPORT_KEY: dict[str, str] = {
    "nfl": "americanfootball_nfl",
    "ncaaf": "americanfootball_ncaaf",
    "cfb": "americanfootball_ncaaf",
    "ncaa football": "americanfootball_ncaaf",
    "college football": "americanfootball_ncaaf",
    "nba": "basketball_nba",
    "wnba": "basketball_wnba",
    "ncaab": "basketball_ncaab",
    "ncaa basketball": "basketball_ncaab",
    "ncaa men's basketball": "basketball_ncaab",
    "men's college basketball": "basketball_ncaab",
    "ncaaw": "basketball_wncaab",
    "wncaab": "basketball_wncaab",
    "ncaa women's basketball": "basketball_wncaab",
    "women's college basketball": "basketball_wncaab",
}

_RE_NBA = re.compile(r"\bNBA\b", re.I)
_RE_WNBA = re.compile(r"\bWNBA\b", re.I)
_RE_WNCAAB_EXPLICIT = re.compile(r"\b(?:WNCAAB|NCAAW)\b", re.I)
_RE_COLLEGE_BASKETBALL_PHRASE = re.compile(
    r"\b(?:NCAAB|College\s+Basketball|NCAA\s+(?:(?:Men|Women)['’]?s\s+)?Basketball|March\s+Madness)\b",
    re.I,
)
_RE_WOMENS_MARKER = re.compile(r"(?:\bwomen(?:['’]?s)?\b|\(\s*W\s*\))", re.I)
_RE_MENS_MARKER = re.compile(r"(?:\bmen(?:['’]?s)?\b|\(\s*M\s*\))", re.I)
_RE_NFL = re.compile(r"\b(?:NFL|Super\s+Bowl)\b", re.I)
_RE_NCAAF = re.compile(
    r"\b(?:NCAAF|CFB|NCAA\s+Football|College\s+Football|CFP|Heisman)\b",
    re.I,
)
_RE_AMBIGUOUS_COLLEGE = re.compile(r"\b(?:NCAA|college)\b", re.I)


def _league_sport_category(sport_key: str) -> Optional[str]:
    if sport_key in _FOOTBALL_KEYS:
        return "football"
    if sport_key in _BASKETBALL_KEYS:
        return "basketball"
    return None


def _title_league_signals(name: Optional[str]) -> tuple[set[str], bool]:
    """Return ``(matched_league_keys, has_ambiguous_college_token)`` from ``name``."""
    text = (name or "").strip()
    if not text:
        return set(), False
    matched: set[str] = set()
    if _RE_NBA.search(text):
        matched.add("basketball_nba")
    if _RE_WNBA.search(text):
        matched.add("basketball_wnba")
    has_wncaab_explicit = bool(_RE_WNCAAB_EXPLICIT.search(text))
    has_college_hoops = bool(_RE_COLLEGE_BASKETBALL_PHRASE.search(text))
    has_womens = bool(_RE_WOMENS_MARKER.search(text))
    has_mens = bool(_RE_MENS_MARKER.search(text))
    if has_wncaab_explicit or (has_college_hoops and has_womens):
        matched.add("basketball_wncaab")
    if has_college_hoops and (not has_womens or has_mens):
        if re.search(r"\bNCAAB\b", text, re.I) or not has_womens or has_mens:
            matched.add("basketball_ncaab")
    if _RE_NFL.search(text):
        matched.add("americanfootball_nfl")
    if _RE_NCAAF.search(text):
        matched.add("americanfootball_ncaaf")
    has_college_word = bool(_RE_AMBIGUOUS_COLLEGE.search(text))
    return matched, has_college_word


def _compatible_category(sport_key: str, llm_sport_category: Optional[str]) -> bool:
    cat = (llm_sport_category or "").strip().lower()
    if not cat or cat in {"other", "unknown"}:
        return True
    return cat == _league_sport_category(sport_key)


def _has_same_sport_conflict(
    candidate: str,
    title_signals: set[str],
    has_college_word: bool,
) -> bool:
    sport_cat = _league_sport_category(candidate)
    if not sport_cat:
        return False
    same_sport_signals = {k for k in title_signals if _league_sport_category(k) == sport_cat}
    if any(k != candidate for k in same_sport_signals):
        return True
    if candidate in {"basketball_nba", "basketball_wnba", "americanfootball_nfl"} and has_college_word:
        return True
    return False


def resolve_futures_league_sport_key(
    *,
    sport_key: Optional[str] = None,
    source: Optional[str] = None,
    external_id: Optional[str] = None,
    market_metadata: Any = None,
    llm_league: Optional[str] = None,
    llm_sport_category: Optional[str] = None,
    name: Optional[str] = None,
) -> Optional[str]:
    """Resolve the established football/basketball league sport_key for a futures market."""
    if sport_key:
        return sport_key

    title_signals, has_college_word = _title_league_signals(name)

    # Ambiguous multi-league title in the same sport -> never pick one.
    if len(title_signals & _BASKETBALL_KEYS) > 1 or len(title_signals & _FOOTBALL_KEYS) > 1:
        return None
    if (title_signals & {"basketball_nba", "basketball_wnba"}) and has_college_word:
        return None
    if ("americanfootball_nfl" in title_signals) and has_college_word:
        return None

    # 1. Venue series / event / slug
    event_slug = market_event_slug(market_metadata)
    venue_key = market_league_sport_key(source, external_id, event_slug)
    if (
        venue_key in _SUPPORTED_KEYS
        and _compatible_category(venue_key, llm_sport_category)
        and not _has_same_sport_conflict(venue_key, title_signals, has_college_word)
    ):
        return venue_key
    if event_slug:
        slug_signals, slug_college = _title_league_signals(event_slug.replace("-", " "))
        if len(slug_signals) == 1 and not slug_college:
            sole_slug = next(iter(slug_signals))
            if (
                _compatible_category(sole_slug, llm_sport_category)
                and not _has_same_sport_conflict(sole_slug, title_signals, has_college_word)
            ):
                return sole_slug

    # 2. Stored canonical llm_league
    if isinstance(llm_league, str) and llm_league.strip():
        mapped = _LLM_LEAGUE_TO_SPORT_KEY.get(llm_league.strip().lower())
        if (
            mapped in _SUPPORTED_KEYS
            and _compatible_category(mapped, llm_sport_category)
            and not _has_same_sport_conflict(mapped, title_signals, has_college_word)
        ):
            return mapped

    # 3. Single explicit league signal in the market's own title
    if len(title_signals) == 1:
        sole = next(iter(title_signals))
        if (
            _compatible_category(sole, llm_sport_category)
            and not _has_same_sport_conflict(sole, title_signals, has_college_word)
        ):
            return sole

    return None


def resolved_futures_sport_key(market: Any) -> Optional[str]:
    """Resolve ``sport_key`` safely from an ORM ``FuturesMarket`` or duck-typed mock."""
    if market is None:
        return None
    sport_rel = getattr(market, "sport", None)
    existing = getattr(sport_rel, "key", None) if sport_rel is not None else None
    if existing:
        return str(existing)
    return resolve_futures_league_sport_key(
        sport_key=None,
        source=getattr(market, "source", None),
        external_id=getattr(market, "external_id", None),
        market_metadata=getattr(market, "market_metadata", None),
        llm_league=getattr(market, "llm_league", None),
        llm_sport_category=getattr(market, "llm_sport_category", None),
        name=getattr(market, "name", None),
    )

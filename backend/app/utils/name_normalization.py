"""Single source of truth for team/player name normalization and matching.

Every module that needs to compare, normalize, or deduplicate names
should import from here. Do NOT create new matching functions elsewhere.

Public API:
    strip_diacritics(s)       — Remove accents/diacritics, handle ø→o etc.
    normalize_name(name)      — Canonical: lowercase, strip diacritics, strip suffixes
    normalize_team_name(name) — For team matching keys: strip diacritics, periods, parens
    match_key(name)           — Alphanumeric-only dedup key (for golfer/nominee matching)
    clean_slug(name)          — URL-safe slug from a name
    token_overlap_score(a, b) — Jaccard-like fuzzy score (0.0-1.0)
    names_match(a, b)         — Boolean: do these names refer to the same entity?
    names_match_one_team(a, b) — names_match, minus names proven to be two teams (for rails that write)
    expand_city_abbreviations(s) — Expand standalone city abbreviations ("la" → "los angeles")
"""

import re
import unicodedata
from functools import lru_cache

from app.config.diacritic_search_folds import DIACRITIC_SEARCH_FOLDS
from app.config.major_team_search import MAJOR_TEAM_SEARCH_CASES
from app.utils.team_short_name import school_label

# Reserve/youth team suffixes to strip during normalization
_RESERVE_SUFFIX_RE = re.compile(
    r"\s+(?:reserves?|ii|iii|iv|b|c|u\d{1,2}|under[\s-]?\d{1,2}|youth|academy|women|w|2)\s*$",
    re.IGNORECASE,
)

# Apostrophe-like characters to unify
_APOSTROPHE_CHARS = ("\u2018", "\u2019", "\u02BB", "\u02BC", "\u0060", "\u00B4", "\u2032")

# Stopwords for token-overlap scoring — team name fragments that don't carry identity
_MATCH_STOPWORDS = frozenset({
    "the", "of", "at", "and", "de",
    "fc", "sc", "cf", "ac", "as", "us",
})

# College abbreviations expanded during token overlap scoring.
# "St." → "State", "Mt." → "Mount", etc.
_COLLEGE_ABBREVIATIONS: dict[str, str] = {
    "st.": "state",
    "st": "state",      # some sources omit the period
    "mt.": "mount",
    "mt": "mount",
    "n.": "north",
    "s.": "south",
    "e.": "east",
    "w.": "west",
}

#: #2318: "St." is State only after a school's name. At the front ("St. Louis") and
#: after these words ("Mount St. Mary's", "FC St. Pauli") it is Saint, so `St. Louis`
#: no longer shares the word `state` with `Louisiana State`.
_BEFORE_SAINT = _MATCH_STOPWORDS | {"mount", "mt", "mt.", "port", "fort"}

# Common city abbreviations used by ESPN and other sources.
# Applied during token overlap scoring so "LA Clippers" matches "Los Angeles Clippers".
_CITY_ABBREVIATIONS: dict[str, str] = {
    "la": "los angeles",
    "ny": "new york",
    "nyk": "new york",
    "lv": "las vegas",
    "kc": "kansas city",
    "ok": "oklahoma",
    "okc": "oklahoma city",
    "gb": "green bay",
    "tb": "tampa bay",
    "sa": "san antonio",
    "sf": "san francisco",
    "sl": "st louis",
    "stl": "st louis",
    "no": "new orleans",
    "nola": "new orleans",
    "ne": "new england",
    "dc": "washington",
    "phx": "phoenix",
    "jax": "jacksonville",
    "min": "minnesota",
    "mil": "milwaukee",
    "den": "denver",
    "det": "detroit",
    "phi": "philadelphia",
    "ind": "indianapolis",
    "atl": "atlanta",
    "chi": "chicago",
    "cin": "cincinnati",
    "cle": "cleveland",
    "dal": "dallas",
    "hou": "houston",
    "mem": "memphis",
    "mia": "miami",
    "sac": "sacramento",
    "cha": "charlotte",
    "por": "portland",
    "orl": "orlando",
    "pit": "pittsburgh",
    "bal": "baltimore",
    "sea": "seattle",
    "bos": "boston",
    "buf": "buffalo",
}

_GENERAL_ABBREVIATIONS: dict[str, str] = {
    "fed": "federal reserve",
    "gdp": "gross domestic product",
    "scotus": "supreme court",
    "potus": "president",
    "vpotus": "vice president",
    "nyc": "new york city",
    "uk": "united kingdom",
    "eu": "european union",
    "ai": "artificial intelligence",
    "who": "world health organization",
    "un": "united nations",
    "imf": "international monetary fund",
    "epa": "environmental protection agency",
    "fda": "food and drug administration",
    "cpi": "consumer price index",
    "gop": "republican",
    "dem": "democrat",
    "doj": "department of justice",
    "sec": "securities and exchange commission",
}

#: One country, two spellings, and the feeds disagree on which (#8675). ESPN
#: writes `Türkiye`, `Czechia` and `Bosnia-Herzegovina`; the Odds API, whose
#: rows the Nations League fixtures are, writes `Turkey`, `Czech Republic` and
#: `Bosnia & Herzegovina`. No stage of :func:`names_match` sees either pair as
#: one team — the first two share no token at all — so once ESPN's board is
#: read for the competition, the registry's structured match would CREATE a
#: second row for each of those games instead of joining the one we have.
#:
#: Keys and values are `normalize_name` output, and the fold is WHOLE-NAME
#: only: the only equalities it adds are between spellings listed here.
_NATION_NAME_ALIASES: dict[str, str] = {
    "turkiye": "turkey",
    "czechia": "czech republic",
    "bosnia-herzegovina": "bosnia & herzegovina",
    "bosnia and herzegovina": "bosnia & herzegovina",
    "korea republic": "south korea",  # FIFA's name for it (#2046)
}

#: One club, two names, and no stage of :func:`names_match` can see it (#3391).
#: The Odds API writes `Los Angeles FC`; ESPN writes `LAFC`. `lafc` is a single
#: token, so the overlap stage has nothing to share and the suffix stage nothing
#: to contain — while `Los Angeles FC` DOES reach `LA Galaxy` by overlap. So the
#: ESPN claim for every LAFC fixture failed the registry's structured match
#: against the Odds row already holding the markets and CREATED a second row:
#: production 2026-09-26 carries seven such pairs back to 08-29, tonight's
#: FC Dallas v LAFC with 96 markets on one row and none on the other.
#:
#: Same shape as :data:`_NATION_NAME_ALIASES`: keys and values are
#: `normalize_name` output and the fold is WHOLE-NAME only, so `LAFC` still does
#: not reach `LA Galaxy`. (A reserve suffix is stripped by `normalize_name`
#: before this runs, for every name alike; this table does not change that.)
_CLUB_NAME_ALIASES: dict[str, str] = {
    "lafc": "los angeles fc",
    # #13238: Bundesliga exonym (ESPN/Polymarket/Kalshi "FC Cologne" vs
    # Odds API "1. FC Köln", live pair 15351899 / 15342140 on 2026-11-20).
    "fc cologne": "1. fc koln",
    # #13238: EuroLeague club spellings (Odds API vs Polymarket/Kalshi,
    # live pairs 15350440 / 15348467, 15349594 / 15348468 / 15350188,
    # 15349544 / 15348466 / 15350189, and upcoming 15351534 / 15351541).
    "fc barcelona basquet": "barcelona",
    "besiktas j. k.": "besiktas",
    "besiktas jk": "besiktas",
    "kk partizan nis": "partizan",
    "kk partizan belgrade": "partizan",
    "olympiacos b. c.": "olympiacos",
    "bc olympiakos piraeus": "olympiacos",
    "fenerbahce sk": "fenerbahce",
    "fc bayern munchen": "bayern munich",
    "pallacanestro olimpia milano": "olimpia milano",
    "baskonia vitoria-gasteiz": "saski baskonia",
    "anadolu efes sk": "anadolu efes",
    "maccabi tel-aviv": "maccabi tel aviv",
    "hapoel tel-aviv": "hapoel tel aviv",
    "asvel lyon-villeurbanne": "asvel lyon villeurbanne",
    # #13142: Women's college basketball spelling (pair 15347844 / 15351848).
    "little rock trojans": "arkansas-little rock trojans",
    # #15983: Men's college basketball spelling — ESPN "UT Martin Skyhawks"
    # vs Odds API "Tenn-Martin Skyhawks" (event 15362825).
    "ut martin skyhawks": "tenn-martin skyhawks",
    # #13594: UEFA Europa League / Conference League club spellings where Odds API,
    # Polymarket, and Kalshi rows split (measured Nov 26, 2026). Note: Inter Milan
    # / Internazionale stays OUT of _CLUB_NAME_ALIASES per #6215 / #7441 tests.
    "ferencvarosi": "ferencvaros tc",
    "qairat fk": "fc kairat",
    "heart of midlothian": "hearts",
    "heart of midlothian fc": "hearts",
    "fc kobenhavn": "fc copenhagen",
    "crvena zvezda": "red star belgrade",
    "kuopion ps": "kups kuopio",
    "k. sint-truidense vv": "sint truiden",
    "omonia nicosia": "omonoia fc",
}


def nation_spelling(name: str | None) -> str | None:
    """The one spelling of a country a feed writes two ways, or None. #8818.

    WHOLE NAME ONLY, and deliberately not through :func:`normalize_name`: that
    strips reserve/youth suffixes, so `Czechia U21` would come back as the
    senior side's spelling and fold two squads into one card. Here the name must
    BE the alias key once diacritics, case and runs of spaces are gone.

    Examples:
        "Czechia"                -> "czech republic"
        "Türkiye"                -> "turkey"
        "Bosnia-Herzegovina"     -> "bosnia & herzegovina"
        "Czechia U21"            -> None
        "Czech Republic"         -> None   (already the one spelling)
    """
    if not name:
        return None
    key = " ".join(strip_diacritics(name).lower().split())
    return _NATION_NAME_ALIASES.get(key)


def expand_search_terms(terms: list[str]) -> list[tuple[str, str | None]]:
    """Expand search terms using city, general abbreviation and diacritic folds.

    Returns a list of (original_term, expanded_or_None) tuples.
    Example: ["LA", "mayor"] → [("LA", "los angeles"), ("mayor", None)]

    #6977 adds the third dictionary, and it is LAST on purpose — it fills an
    empty expansion slot and never displaces one, so `la` keeps `los angeles`.
    Measured at generation time, the fold keys do not collide with the city (42),
    general (19) or sport-synonym (13) dictionaries at all, so the ordering is
    belt-and-braces rather than a live tie-break.

    The fold is what lets a plain keyboard reach accented rows: `atletico` →
    `atlético`, which the route then spends as the ordinary second ILIKE it
    already builds for every expansion. Folding the QUERY rather than the column
    is the whole point — `unaccent` is not installed here, and a functional fold
    over `events.home_team_name` would defeat the `gin_trgm_ops` index and
    reproduce the seq scan that got LAT-P002 reverted. See
    `app/config/diacritic_search_folds.py` for the corpus and the measurement.
    """
    from app.utils.search_instant_page import recall

    alternatives = recall(terms)
    if alternatives:
        return [(term, alt if alt != term.lower() else None) for term, alt in zip(terms, alternatives, strict=True)]
    result: list[tuple[str, str | None]] = []
    for index, term in enumerate(terms):
        lower = term.lower()
        expansion = (
            _CITY_ABBREVIATIONS.get(lower)
            or _GENERAL_ABBREVIATIONS.get(lower)
            # #3391: `lafc` also asks for `los angeles fc`, so the Odds row that
            # holds an LAFC game's price is on the page beside ESPN's row and the
            # serve fold can join them. Before this, "lafc" retrieved only the
            # ESPN row and printed "No price yet" beside a priced game.
            or _CLUB_NAME_ALIASES.get(lower)
            or DIACRITIC_SEARCH_FOLDS.get(lower)
            # #8818: `czechia` also asks for `czech republic`, the #3391 shape
            # for a country. Polymarket's `Czechia v England` and the Nations
            # League row `Czech Republic v England` are one game; "czechia"
            # retrieved only the copy (letter badges, venue price only) and the
            # serve fold never saw the pair. LAST, so `turkiye` keeps its
            # diacritic fold to `türkiye`.
            or nation_spelling(term)
            # #9836: `ohio st` also asks for `state`. LAST, and only after a
            # first word — see `college_state_query`.
            or college_state_expansion(index, lower)
        )
        result.append((term, expansion))
    return result


# #9836 — the `St.` a reader types for `State`. Production 2026-09-30 13:4xZ,
# `/api/events/search`: `ohio st`, `penn st` and `iowa st` served no team and no
# game, only Kalshi's `Ohio St.` markets, while `ohio state` served the team and
# 11 games (and none of Kalshi's `Ohio St.` markets). Both the Teams gate and the
# game arms require every typed word to be a WHOLE word of the name, and `st` is
# not a word of "Ohio State Buckeyes". `michigan st` worked only because some
# source stores that school as "Michigan St".
#
# The expansion is ADDED, never substituted: `st` keeps reaching Kalshi's
# `Ohio St.` rows and `state` reaches the team and its games. A LEADING `st` is
# Saint (`st louis`, `st johns`) and is left alone, the rule
# `normalize_team_name_for_matching` already applies. An interior one
# (`mount st marys`) also asks for `state`, which is harmless because every other
# word must still match.
_STATE_ABBREVIATION_TOKENS = frozenset({"st", "st."})


def college_state_expansion(index: int, lower: str) -> str | None:
    """`"state"` for a `st`/`st.` that is not the query's first word, else None (#9836)."""
    if index > 0 and lower in _STATE_ABBREVIATION_TOKENS:
        return "state"
    return None


def college_state_query(q: str) -> str | None:
    """`q` with every non-leading `st`/`st.` spelled `state`, or None (#9836).

    ``"ohio st"`` -> ``"ohio state"``; ``"st louis"`` -> None. The Teams gate is
    full-text over the WHOLE query, not per-term pairs, so like
    :func:`diacritic_fold_query` the expansion reaches it as a rewritten query
    that the gate ORs beside the typed one. None is every query without the
    abbreviation, and on that path the caller builds exactly the SQL it builds
    today.
    """
    tokens = q.split()
    rewritten = [
        college_state_expansion(index, token.lower()) or token
        for index, token in enumerate(tokens)
    ]
    if rewritten == tokens:
        return None
    return " ".join(rewritten)


def college_state_abbreviated_names(name: str | None) -> tuple[str, ...]:
    """A school's own name with a non-leading `State` spelled `St`, or () (#9836).

    ``"Ohio State Buckeyes"`` -> ``("Ohio St Buckeyes",)``; ``"State College
    Spartans"`` (leading) and every name without the word -> ``()``. Production
    2026-09-30 16:4xZ, web v5325: `ohio st` carded Ohio State but led its games
    with Kent State v Ohio Bobcats, because the card's evidence read `ohio st` as
    a prefix of "Ohio State Buckeyes" (MC1B), not as every word owned (MC1), and
    #9044's split-words key only arms at MC1. The mirror of
    :func:`college_state_query`, on the row side, so the scorer ranks on the
    row's OWN name. Scoring evidence only, never shown.
    """
    words = (name or "").split()
    rewritten = [
        "St" if index > 0 and word.casefold() == "state" else word
        for index, word in enumerate(words)
    ]
    if rewritten == words:
        return ()
    return (" ".join(rewritten),)


# #9859 — the city a reader abbreviates in front of a club. Production 2026-09-30
# 15:4xZ, `/api/events/search`: `sf giants`, `la kings`, `ny rangers`, `kc royals`
# and eight more served no team card (the dropdown offered each one), `sf giants`
# led its games with San Francisco 49ers @ New York Giants, and `la angels`
# carded the Clippers and the Galaxy. The game rails already expand `sf` per word;
# the Teams gate is full-text over the WHOLE query, and `sf` is not a word of
# "San Francisco Giants".
#
# LEADING only, and only in front of more words: the city comes first in a club's
# name, and a bare `la` or `ny` is asking for more than one club. Added beside the
# typed query, never substituted, so Kalshi's `LA Rams vs PHI Eagles` rows keep
# the `la` they are found by.


def city_abbreviation_query(q: str | None) -> str | None:
    """`q` with a leading city abbreviation spelled out, or None (#9859).

    ``"sf giants"`` -> ``"san francisco giants"``; ``"la"``, ``"giants sf"`` and
    every query without the abbreviation -> None, and on that path the caller
    builds exactly the SQL it builds today.
    """
    tokens = (q or "").split()
    if len(tokens) < 2:
        return None
    city = _CITY_ABBREVIATIONS.get(tokens[0].lower())
    if city is None:
        return None
    return " ".join([city, *tokens[1:]])


def _city_words(text: str) -> list[str]:
    return text.lower().replace(".", " ").split()


#: city words -> every abbreviation of that city, longest city first so
#: "Oklahoma City Thunder" is read as `oklahoma city` and never as `oklahoma`.
_CITY_ABBREVIATIONS_BY_CITY: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = tuple(
    sorted(
        (
            (tuple(_city_words(city)), tuple(a for a, c in _CITY_ABBREVIATIONS.items() if c == city))
            for city in dict.fromkeys(_CITY_ABBREVIATIONS.values())
        ),
        key=lambda pair: -len(pair[0]),
    )
)


def city_abbreviated_names(name: str | None) -> tuple[str, ...]:
    """A club's own name with its city abbreviated, every way a reader types it (#9859).

    ``"San Francisco Giants"`` -> ``("SF giants",)``; ``"St. Louis Cardinals"`` ->
    ``("SL cardinals", "STL cardinals")``; ``"Oklahoma City Thunder"`` ->
    ``("OKC thunder",)``. Empty when the name does not open with a city in the
    table, or is only the city (`Washington`). Derived from the row's OWN name, so
    the scorer ranks it on evidence it owns. Scoring evidence only, never shown:
    the rest of the name comes back lowercased, periods dropped (`St.Louis`).
    """
    lowered = _city_words(name or "")
    for city, abbreviations in _CITY_ABBREVIATIONS_BY_CITY:
        if tuple(lowered[: len(city)]) != city:
            continue
        rest = " ".join(lowered[len(city):])
        return tuple(f"{a.upper()} {rest}" for a in abbreviations) if rest else ()
    return ()


def diacritic_fold_query(q: str) -> str | None:
    """Rewrite a typed query into the spelling the venues store, or None (#6977).

    ``"Atletico Madrid"`` -> ``"atlético Madrid"``. Returns None when no token has
    a fold, which is the overwhelming majority of queries and the path on which
    every caller must build exactly the SQL it builds today.

    This exists because the Teams surface cannot use the per-term expansion above:
    :func:`_build_team_search_filter` gates on a full-text match over the WHOLE
    query string, not on ``(term, expansion)`` pairs, so a fold has to arrive as a
    rewritten query. Splitting on whitespace matches how that route derives its
    terms (``_q_identity.strip().split()``), so the two cannot disagree about what
    a token is.
    """
    tokens = q.split()
    folded = [DIACRITIC_SEARCH_FOLDS.get(t.lower(), t) for t in tokens]
    if folded == tokens:
        return None
    return " ".join(folded)


# Special letter transliterations not handled by NFD decomposition.
#
# These are the Latin letters that carry their mark INSIDE the glyph, so NFD has
# nothing to decompose and a "strip the combining marks" fold leaves them intact
# — and then whatever runs next deletes them. Deleting one does not shorten a
# word, it SPLITS it: `Bodø/Glimt` becomes the two tokens `bod` and `glimt`, and
# `bod` is not a word anything else will ever match (#5878).
#
# The right-hand sides are not transliteration theory; they are what the venues
# actually write. Measured 2026-09-13 over 5,614 distinct club names on StatPal's
# own soccer boards (offsets -2, -1, 1, 2, 3, 5) — not one of them carries any
# letter in this table, and every club we spell with one is spelled there with
# the expansion below: `Bodo/Glimt`, `Tromso`, `Lillestrom`, `Brondby`, `Koge`,
# `Sonderjyske`, `Preussen Munster`, `Grossaspach`, `Widzew Lodz`, `Slask
# Wroclaw`, `Zaglebie`, `Nordsjaelland`, `Breidablik`.
#
# Eight of these code points are present in production team names today (ø Ø ł Ł
# ß æ ð ı, over 438 events); the rest are the closure of the same character
# class. A transliteration is a property of the alphabet, not a guess about one
# club, so an unused row costs nothing and a missing row costs a split token.
_EXTRA_TRANSLITERATIONS = str.maketrans({
    "ø": "o", "Ø": "O",
    "đ": "d", "Đ": "D",
    "ł": "l", "Ł": "L",
    "ß": "ss", "ẞ": "SS",
    "æ": "ae", "Æ": "AE",
    "œ": "oe", "Œ": "OE",
    "ð": "d", "Ð": "D",
    "þ": "th", "Þ": "TH",
    "ı": "i",
})

#: The same table, public, for normalizers that cannot call
#: :func:`strip_diacritics` because they need NFKC/NFKD rather than NFD —
#: :func:`app.utils.nfl_team_matching.normalize_team` is the one. It shares the
#: TABLE so the two folds cannot drift; it does not share the function, because
#: the compatibility pass it runs first is load-bearing for its own callers.
EXTRA_TRANSLITERATIONS = _EXTRA_TRANSLITERATIONS

# Sponsor suffixes stripped during slug generation
_SPONSOR_SUFFIX_RE = re.compile(
    r"\s+(?:presented|sponsored|hosted|powered)\s+by\s+.*$",
    re.IGNORECASE,
)


@lru_cache(maxsize=16384)  # #10090: pure; the receipt composer calls it per row per composition
def strip_diacritics(s: str) -> str:
    """Remove diacritical marks and transliterate special characters.

    Handles both standard combining marks (é→e, ñ→n) and special letters
    that NFD doesn't decompose (ø→o, đ→d, ł→l, ß→ss).

    Examples:
        "Höjgaard" -> "Hojgaard"
        "Hovland"  -> "Hovland"
        "Strauß"   -> "Strauss"
    """
    s = s.translate(_EXTRA_TRANSLITERATIONS)
    nfd = unicodedata.normalize("NFD", s)
    return "".join(c for c in nfd if unicodedata.category(c) != "Mn")


def normalize_team_name(name: str) -> str:
    """Normalize a team name for matching/deduplication.

    Strips diacritics, lowercases, removes trailing periods, removes
    periods before spaces ("St. Louis" → "St Louis"), and strips
    parenthetical suffixes like "(W)" or "(Res)".

    This is the canonical version — used by playoffs, march madness,
    admin endpoints, and anywhere team names need to be compared.

    Examples:
        "St. Louis Cardinals" -> "st louis cardinals"
        "Borussia Dortmund (Res)" -> "borussia dortmund"
        "A's" -> "a's"
    """
    n = strip_diacritics(name).lower().strip()
    n = n.rstrip(".")
    n = re.sub(r"\.(?=\s)", "", n)
    n = re.sub(r"\s*\(.*\)$", "", n)
    return n.strip()


def match_key(name: str) -> str:
    """Create an alphanumeric-only dedup key from a name.

    Strips diacritics, lowercases, removes "the " prefix, truncates
    at colon, removes all non-alphanumeric characters except spaces,
    and collapses whitespace. Used for golfer/nominee deduplication
    where different sources format names differently.

    Examples:
        "The Masters" -> "masters"
        "Scottie Scheffler: Top 5" -> "scottie scheffler"
        "Rory McIlroy" -> "rory mcilroy"
    """
    key = strip_diacritics(name).lower()
    key = re.sub(r"^the\s+", "", key)
    key = key.split(":")[0]
    key = re.sub(r"[^a-z0-9\s]", "", key)
    return re.sub(r"\s+", " ", key).strip()


def clean_slug(name: str) -> str:
    """Create a URL-safe slug from a name.

    Strips sponsor suffixes ("presented by ..."), lowercases, and
    replaces non-alphanumeric characters with hyphens.

    Examples:
        "The Masters Tournament" -> "the-masters-tournament"
        "Valero Texas Open presented by Mastercard" -> "valero-texas-open"
    """
    name = _SPONSOR_SUFFIX_RE.sub("", name)
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


@lru_cache(maxsize=16384)  # #10090: pure string -> string
def normalize_name(name: str) -> str:
    """Canonical name normalization: lowercase, strip diacritics, unify apostrophes,
    strip reserve/youth suffixes.

    Examples:
        "Skarsgård" -> "skarsgard"
        "Boston Celtics II" -> "boston celtics"
        "  Boston Red Sox  " -> "boston red sox"
    """
    if not name:
        return ""
    stripped = strip_diacritics(name)
    # Unify apostrophe-like characters
    for ch in _APOSTROPHE_CHARS:
        stripped = stripped.replace(ch, "'")
    # Normalize period-without-space: "St.Louis" → "St. Louis"
    stripped = re.sub(r'\.([A-Za-z])', r'. \1', stripped)
    # Lowercase, strip whitespace
    result = stripped.lower().strip()
    # Strip reserve/youth suffixes
    result = _RESERVE_SUFFIX_RE.sub("", result).strip()
    return result


# College feeds (Kalshi above all) write a trailing "State" as "St." —
# "Ball St.", "Ohio St.", "Boise St.". The same two letters mean "Saint" when
# they LEAD a name ("St. Louis Cardinals", "St. Francis Fighting Saints") or sit
# interior to one ("Mount St. Mary's"), so the expansion is position-guarded:
# only a trailing abbreviation qualifies, and only when something precedes it.
_TRAILING_STATE_RE = re.compile(r"(?<=\S)\s+St\.?$", re.IGNORECASE)

# A token-trailing period carries no identity: "Youngstown St Penguins" and
# "Youngstown St." name the same school.
_TOKEN_TRAILING_PERIOD_RE = re.compile(r"\.(?=\s|$)")

# A doubles pair is one side written three ways (#8722): Kalshi "Alcaraz /
# Mensik", Polymarket "Alcaraz/Mensik", StatPal "Birrell/ Stearns". The spacing
# around the slash carries no identity, and while it differed no Kalshi doubles
# market ever met a Polymarket doubles row — 44 matches in the 21 days to
# 2026-09-25 were two rows each, the Kalshi one timed hours after the match.
_PAIR_SLASH_RE = re.compile(r"\s*/\s*")


def expand_trailing_state_abbrev(name: str) -> str:
    """Expand a trailing "St."/"St" abbreviation to "State".

    Case and diacritics are preserved, so the result is safe to feed straight
    into an ILIKE pattern. Names that do not end in the abbreviation — and
    names where "St." leads or sits interior — are returned unchanged.

    Examples:
        "Ball St."             -> "Ball State"
        "Michigan St"          -> "Michigan State"
        "St. Louis Cardinals"  -> "St. Louis Cardinals"   (Saint, not State)
        "Mount St. Mary's"     -> "Mount St. Mary's"      (Saint, not State)
    """
    if not name:
        return name
    return _TRAILING_STATE_RE.sub(" State", name)


@lru_cache(maxsize=16384)  # #10090: pure string -> string
def normalize_team_name_for_matching(name: str) -> str:
    """`normalize_name` plus the college-feed variations that otherwise block a
    correct market → event link.

    Unlike `expand_trailing_state_abbrev` — which feeds an ILIKE pattern, where
    a wrong guess costs a wrong candidate row — this is a CANONICAL form used to
    compare two names to each other. It expands "st"/"st." in any position but
    the first, because both sides receive the identical treatment: an expansion
    that is linguistically wrong ("Mount St. Mary's" -> "mount state mary's") is
    harmless as long as it is applied consistently and collides no two distinct
    teams. A LEADING "st." is left alone — that one really is "Saint", and
    "St. Louis" must never read as a state school.

    Examples:
        "Ball St."               -> "ball state"
        "Youngstown St Penguins" -> "youngstown state penguins"
        "St. Louis Cardinals"    -> "st louis cardinals"
        "Alcaraz / Mensik"       -> "alcaraz/mensik"
    """
    normalized = normalize_name(name)
    if not normalized:
        return ""
    normalized = _TOKEN_TRAILING_PERIOD_RE.sub("", normalized)
    normalized = _PAIR_SLASH_RE.sub("/", normalized)
    tokens = normalized.split()
    return " ".join(
        "state" if i > 0 and token == "st" else token
        for i, token in enumerate(tokens)
    )


def _expand_abbreviations(name: str) -> str:
    """Expand common abbreviations in a normalized name.

    Handles city abbreviations ("la" -> "los angeles") and college
    abbreviations ("st." -> "state", "mt." -> "mount").
    Only expands when the abbreviation appears as a standalone word.
    """
    words = name.split()
    expanded: list[str] = []
    for w in words:
        if w in _CITY_ABBREVIATIONS:
            expanded.append(_CITY_ABBREVIATIONS[w])
        elif w in ("st", "st.") and (not expanded or expanded[-1] in _BEFORE_SAINT):
            expanded.append("saint")
        elif w in _COLLEGE_ABBREVIATIONS:
            expanded.append(_COLLEGE_ABBREVIATIONS[w])
        else:
            expanded.append(w)
    return " ".join(expanded)


def expand_city_abbreviations(normalized: str) -> str:
    """Expand standalone city abbreviations in an already-normalized name (#10304).

    Public wrapper over :data:`_CITY_ABBREVIATIONS` for modules that normalize
    names their own way but must still read what ESPN prints: "la clippers"
    becomes "los angeles clippers". College abbreviations are deliberately NOT
    expanded here — "st" is "Saint" as often as "State" outside a college feed.
    """
    if not normalized:
        return ""
    return " ".join(_CITY_ABBREVIATIONS.get(w, w) for w in normalized.split())


def token_overlap_score(name_a: str, name_b: str) -> float:
    """Token-overlap scoring: min-coverage model returning 0.0-1.0.

    Computes the minimum of (overlap/words_a, overlap/words_b).
    This prevents partial location matches like "Eastern Kentucky" vs
    "Kentucky" (0.33) and shared mascots like "Air Force Falcons" vs
    "Atlanta Falcons" (0.33).

    Names are normalized and city abbreviations expanded before comparison,
    so "LA Clippers" matches "Los Angeles Clippers" (1.0).
    """
    norm_a = _expand_abbreviations(normalize_name(name_a))
    norm_b = _expand_abbreviations(normalize_name(name_b))
    if not norm_a or not norm_b:
        return 0.0
    # Exclude numeric ordinal prefixes ("1.") so clubs like "1. FC Köln" and
    # "1. FC Heidenheim" / "1. FC Nürnberg" cannot hit 0.5 overlap on {"1."}.
    # Bare club-year numbers ("05" in "FSV Mainz 05") and alphanumeric nicknames
    # ("49ers", "76ers") are kept untouched.
    words_a = {
        w
        for w in norm_a.split()
        if w not in _MATCH_STOPWORDS
        and len(w) > 1
        and not (w.endswith(".") and w[:-1].isdigit())
    }
    words_b = {
        w
        for w in norm_b.split()
        if w not in _MATCH_STOPWORDS
        and len(w) > 1
        and not (w.endswith(".") and w[:-1].isdigit())
    }
    if not words_a or not words_b:
        return 0.0
    overlap = words_a & words_b
    if not overlap:
        return 0.0
    return min(len(overlap) / len(words_a), len(overlap) / len(words_b))


def names_match(name_a: str, name_b: str, *, allow_token_overlap: bool = True) -> bool:
    """Check if two team names refer to the same team.

    Three-stage matching:
    1. Exact match after normalization
    2. Suffix containment at word boundaries (handles "Celtics" matching
       "Boston Celtics", "Red Sox" matching "Boston Red Sox")
    3. Optional token overlap scoring (threshold >=0.5)

    Does NOT match:
    - "Air Force Falcons" vs "Atlanta Falcons" (token overlap ~0.33)
    - "South Carolina State" vs "South Carolina" (not suffix, overlap ~0.67
      but NOT a suffix match so falls through to token overlap which is >0.5
      — this is a known edge case where token overlap disagrees with human
      judgment. We accept this tradeoff.)

    The suffix-only containment strategy is deliberately conservative: prefix
    matching ("South Carolina" in "South Carolina State") is NOT used because
    city/state names are qualifiable and can represent different teams.

    A CANDIDATE FINDER, NOT AN IDENTITY: it says yes to "New York Mets" and "New
    York Yankees", and to "Arizona State" and "Ohio State" (#2046). A rail that
    writes one game's facts onto a row found by name asks
    :func:`names_match_one_team`.
    """
    norm_a = normalize_name(name_a)
    norm_b = normalize_name(name_b)

    if not norm_a or not norm_b:
        return False

    # 1. Exact match — after folding one country's two spellings to one (#8675)
    if norm_a == norm_b:
        return True
    if _NATION_NAME_ALIASES.get(norm_a, norm_a) == _NATION_NAME_ALIASES.get(norm_b, norm_b):
        return True
    if _CLUB_NAME_ALIASES.get(norm_a, norm_a) == _CLUB_NAME_ALIASES.get(norm_b, norm_b):
        return True

    # 2. Suffix containment at word boundaries
    #    "Celtics" matches "Boston Celtics" (suffix)
    #    "Red Sox" matches "Boston Red Sox" (suffix)
    #    But NOT "South Carolina" matching "South Carolina State" (prefix, not suffix)
    shorter, longer = (norm_a, norm_b) if len(norm_a) <= len(norm_b) else (norm_b, norm_a)
    if len(shorter) >= 4:
        shorter_words = shorter.split()
        longer_words = longer.split()
        if len(shorter_words) < len(longer_words):
            # Suffix match only: shorter must match the trailing words
            if longer_words[-len(shorter_words):] == shorter_words:
                return True

    # 3. Token overlap scoring (>=0.5 to catch single-token names like UCLA/VCU)
    return allow_token_overlap and token_overlap_score(name_a, name_b) >= 0.5


#: Words that name an INSTITUTION TYPE rather than an institution. A token from
#: this set can never be the thing that distinguishes two clubs: `Hobart College`
#: and `Hobart Statesmen` are one school, `Athletic Club` and `Athletic Bilbao`
#: are one club. Measured — each entry below is here because it produced a false
#: rival on the 2026-09-14 holdout described in :func:`shared_token_rivals`.
#:
#: `ac`, `fc`, `fk`, `cf`, `sc` are DELIBERATELY ABSENT even though they are also
#: club-type prefixes. Adding `ac` re-admits `AC Milan` as `Inter Milan`, which is
#: exactly the class this predicate exists to refuse, and it buys nothing:
#: `Athletic Club` is already rescued by `club`, and `Qarabag FK` / `Viking FK`
#: must stay rivals. The generic token only has to be absent from ONE side's
#: distinctive set for the pair to stop being rivals, so a shorter list is the
#: safer list.
_INSTITUTION_TYPE_WORDS = frozenset(
    {
        "university", "univ", "college", "academy", "institute", "school",
        "club", "team", "sports", "athletic", "athletics",
        "and", "the", "of",
    }
)


def _token_stems_agree(a: str, b: str) -> bool:
    """One token is the other's abbreviation or inflection.

    `st`/`state`, `bull`/`bulls`, `se`/`southeast`, `nottm`/`nottingham`. A
    difference that is only a spelling of the same word is not a difference
    between two clubs.

    SUBSEQUENCE, not prefix, and `Nottm Forest` is why. A prefix test reads
    `nottm` and `nottingham` as two different words — the abbreviation drops the
    MIDDLE — and that one row is enough to make the veto refuse a real club.
    The same widening fixes `se`/`southeast`.

    Two guards keep the subsequence from becoming a wildcard: the abbreviation
    must share the other's first letter, and it must be at least two characters.
    Without them a one-letter token would agree with everything containing it.
    Measured on the 2026-09-14 holdout, the pairs this now spares are exactly
    the abbreviation shapes; `city`/`manchester` and `state`/`seattle` are still
    unrelated, because a subsequence must keep its ORDER.
    """
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) < 2 or not long.startswith(short[0]):
        return False
    it = iter(long)
    return all(ch in it for ch in short)


# #15647 — one school's name is often part of ANOTHER school's: South Dakota and
# South Dakota State, Kentucky and Eastern Kentucky, Miami and Miami (OH).
# :func:`names_match` reads the shorter name as the longer one's short form, so a
# South Dakota State row could take South Dakota's game: its ESPN id, start and score.

#: A place a school is named after. With a word of :data:`_OTHER_SCHOOL_WORDS`
#: added it names another school.
_SCHOOL_PLACES = frozenset(
    {
        "alabama", "alaska", "arizona", "arkansas", "cal", "california", "carolina",
        "charleston", "colorado", "columbia", "connecticut", "dakota", "delaware",
        "diego", "florida", "georgia", "hampshire", "hawaii", "hawai'i", "houston",
        "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana",
        "maine", "mary's", "maryland", "massachusetts", "mexico", "miami", "michigan",
        "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada",
        "ohio", "oklahoma", "oregon", "orleans", "penn", "pennsylvania", "purdue",
        "tennessee", "texas", "umass", "unc", "usc", "ut", "utah", "virginia",
        "washington", "wisconsin", "xavier",
    }
)

#: What turns one school's name into another's: a kind (State, Tech, A&M), a
#: direction, a branch campus. Never a nickname or a club word, so
#: "Utah" / "Utah Mammoth" and "Minnesota" / "Minnesota United" stay one team.
#: Never a school's own campus either ("Alaska Fairbanks", "Louisiana-Lafayette").
_OTHER_SCHOOL_WORDS = frozenset(
    {
        "state", "tech", "a&m", "a&t", "poly", "christian", "baptist", "wesleyan",
        "methodist", "lutheran", "union", "valley", "atlantic", "pacific",
        "international", "int'l", "gulf", "upstate", "mines", "commonwealth",
        "military", "british", "george", "loyola", "mount", "sam", "stephen", "uc",
        "city", "oh", "ohio", "pa", "la",
        "north", "south", "east", "west", "central", "middle", "northeast",
        "northwest", "southeast", "southwest",
        "anchorage", "antonio", "arlington", "asheville", "bay", "birmingham",
        "bluff", "cc", "charlotte", "chattanooga", "chicago", "christi", "commerce",
        "corpus", "dallas", "duluth", "greensboro", "huntsville", "indianapolis",
        "kearney", "kingsville", "lowell", "lynchburg", "martin", "milwaukee",
        "monroe", "omaha", "parkside", "paso", "pembroke", "pomona", "rock",
        "springfield", "tyler", "vegas", "wayne", "wilmington",
    }
)

#: One spelling per direction, so ESPN's "E Kentucky" is Eastern Kentucky.
_SCHOOL_WORD_FORMS = {
    "n": "north", "northern": "north",
    "s": "south", "southern": "south",
    "e": "east", "eastern": "east",
    "w": "west", "western": "west",
    "c": "central", "cent": "central", "mid": "middle", "mt": "mount",
    "ne": "northeast", "northeastern": "northeast",
    "nw": "northwest", "northwestern": "northwest",
    "se": "southeast", "southeastern": "southeast",
    "sw": "southwest", "southwestern": "southwest",
}

#: Southern, Northwestern, Northeastern and Pacific are whole school names, so any
#: word added to one ("Southern Miss", "Texas Southern") is another school.
_ONE_WORD_SCHOOLS = frozenset(
    {("south",), ("northwest",), ("northeast",), ("pacific",)}
)

#: Schools the feeds write with and without "State". No other school has the
#: shorter name.
_STATE_IS_OPTIONAL = frozenset(
    {
        ("mcneese",),
        ("nicholls",),
        ("grambling",),
        ("sam", "houston"),
        ("middle", "tennessee"),
        ("central", "connecticut"),
        ("southeast", "missouri"),
        ("north", "carolina", "a&t"),
    }
)

_SCHOOL_WORD_RE = re.compile(r"[a-z0-9&']+")


# #2046 — stage 3 of :func:`names_match` accepts any two names that share half their
# words, and the shared half is usually the word that says least: the city in
# "New York Mets" / "New York Yankees", "State" in "Arizona State" / "Ohio State",
# the nickname in "Auburn Tigers" / "Clemson Tigers". So a row for Auburn at Kentucky
# could take Clemson at Arizona's game, one start time and two nicknames alike. The
# rule below reads the words that are LEFT, and refuses only when they prove two teams.

_DIRECTION_WORDS = frozenset({"north", "south", "east", "west", "central"})

#: Words so many teams use that two names sharing only these are two teams.
_SHARED_BY_MANY_WORDS = _DIRECTION_WORDS | {
    "state", "republic", "real", "atletico", "new", "san", "saint",
}

#: Those, and the words an English club adds to its town. Differing in one says two
#: teams ("Manchester United" / "Manchester City"). SHARING a club word is not in the
#: rule above on purpose: `tests/test_league_two_reads_espn_8810.py` pins that a lone
#: `Tranmere Rovers v Rotherham United` is still taken by a `Bristol Rovers v
#: Colchester United` row, and that rail already prefers the right game when both are
#: listed.
_MANY_TEAMS_WORDS = _SHARED_BY_MANY_WORDS | {
    "city", "town", "united", "rovers", "wanderers", "county", "albion",
}

#: Schools written by their initials, spelled out. Initials that are not here are
#: read as unknown, and an unknown word never proves anything.
_SCHOOL_INITIALS = {
    "byu": "brigham young", "etsu": "east tennessee state",
    "fau": "florida atlantic", "fgcu": "florida gulf coast",
    "fiu": "florida international", "liu": "long island", "lsu": "louisiana state",
    "mtsu": "middle tennessee state", "nc": "north carolina",
    "niu": "northern illinois", "njit": "new jersey", "siu": "southern illinois",
    "siue": "southern illinois edwardsville",
    "smu": "southern methodist", "tcu": "texas christian",
    "uab": "alabama birmingham", "ucf": "central florida",
    "ucla": "california los angeles", "uconn": "connecticut",
    "uic": "illinois chicago", "umass": "massachusetts",
    "umbc": "maryland baltimore", "unc": "north carolina",
    "unlv": "nevada las vegas", "usc": "southern california",
    "utep": "texas el paso", "utsa": "texas san antonio",
    "vcu": "virginia commonwealth", "vmi": "virginia military",
    "wku": "western kentucky",
}
_INITIALS_RE = re.compile(r"[A-Z]{2}|[A-Z]\.[A-Z]")
_DOTTED_INITIALS_RE = re.compile(r"\b([a-z])\. ?(?=[a-z]\.)")
_STATE_TAG_RE = re.compile(r"\(([a-z]{2})\)\s*$")


def _plain_words(text: str) -> list[str]:
    """Expanded words of a normalized name, punctuation gone, one form per direction.

    Dotted initials close up first, so "D.C. United" and "DC United" are one name.
    """
    text = _DOTTED_INITIALS_RE.sub(r"\1", text).replace(".", "").replace("-", " ")
    expanded = _expand_abbreviations(text).split()
    words = (re.sub(r"[^a-z0-9&]", "", w) for w in expanded)
    return [_SCHOOL_WORD_FORMS.get(w, w) for w in words if w]


#: "newyorkmets" -> "mets": every NFL, NBA, MLB and NHL team by its full name.
_MAJOR_TEAM_NICKNAMES = {
    "".join(_plain_words(normalize_name(team))): nickname
    for _sport, team, nickname, _typo in MAJOR_TEAM_SEARCH_CASES
}


@lru_cache(maxsize=16384)
def _own_words(name: str) -> tuple[frozenset[str], str, bool, bool]:
    """``(words, nickname, every word is known, a big-league team)``. Pure.

    ``"Arizona State Sun Devils"`` -> ``({"arizona", "state"}, "sun devils", True,
    False)``. A college nickname is cut only when ESPN lists it. A big-league team
    keeps its words and gets its own nickname. A name that is only initials we
    cannot spell out is not known.
    """
    whole = " ".join(normalize_name(name).split())
    major = _MAJOR_TEAM_NICKNAMES.get("".join(_plain_words(whole)))
    school = school_label(whole) or whole
    words: set[str] = set()
    for word in _plain_words(school):
        words.update(_plain_words(_SCHOOL_INITIALS.get(word, word)))
    own = frozenset(
        w
        for w in words
        if len(w) > 1
        and not w.isdigit()
        and w not in _MATCH_STOPWORDS
        and w not in _INSTITUTION_TYPE_WORDS
    )
    unknown = {
        re.sub(r"[().,]", "", word).lower()
        for word in name.split()
        if _INITIALS_RE.search(word)
    }
    if name == name.lower():  # Case is gone, so a very short word may be initials.
        unknown |= {w for w in own if len(w) <= 3}
    unknown -= _SCHOOL_INITIALS.keys() | _CITY_ABBREVIATIONS.keys()
    unknown -= _MATCH_STOPWORDS | _MANY_TEAMS_WORDS
    return (
        own,
        major or whole[len(school):].strip(),
        # "UC Davis" is known by its campus. "OK State" is not known by "State".
        not unknown or bool(own - unknown - _MANY_TEAMS_WORDS),
        major is not None,
    )


def two_teams_by_their_own_words(name_a: str, name_b: str) -> bool:
    """Do the words these two names do NOT share prove two different teams? (#2046)

    Yes, when each name has words of its own, none of them a short form of the
    other's, and one of these holds:

    * one is the full name of a team in the four big US leagues and the other ends
      in another such team's nickname or a college's (``New York Mets`` / ``New York
      Yankees``, ``Texas Rangers`` / ``Texas Longhorns``);
    * all they share is a word many teams use, or a nickname (``Arizona State`` /
      ``Ohio State``, ``Auburn Tigers`` / ``Clemson Tigers``);
    * their own words are both words many teams use (``Manchester United`` /
      ``Manchester City``, ``Eastern Michigan`` / ``Western Michigan``);
    * both end in a US state's letters, and two different ones (``Miami (OH)`` /
      ``Miami (FL)``).

    REFUSES ONLY, and only on words it knows. Two spellings it has never seen
    (``Hertha BSC`` / ``Hertha Berlin``, ``Sporting CP`` / ``Sporting Lisbon``), a
    cut-off name (``Los Angeles L``) or one school under two nicknames
    (``Oklahoma State Cowboys`` / ``Cowgirls``) answer False.
    """
    norm_a, norm_b = normalize_name(name_a or ""), normalize_name(name_b or "")
    for spellings in (_NATION_NAME_ALIASES, _CLUB_NAME_ALIASES):
        if spellings.get(norm_a, norm_a) == spellings.get(norm_b, norm_b):
            return False
    tag_a, tag_b = _STATE_TAG_RE.search(norm_a), _STATE_TAG_RE.search(norm_b)
    if tag_a and tag_b and tag_a.group(1) != tag_b.group(1):
        return True

    words_a, nickname_a, known_a, major_a = _own_words(name_a or "")
    words_b, nickname_b, known_b, major_b = _own_words(name_b or "")
    if (
        (major_a or major_b)
        and nickname_a
        and nickname_b
        # "Portland Blazers" is still the Trail Blazers.
        and nickname_a not in nickname_b
        and nickname_b not in nickname_a
    ):
        return True

    shared = words_a & words_b
    own_a, own_b = words_a - shared, words_b - shared
    if not own_a or not own_b or not known_a or not known_b:
        return False
    if any(_token_stems_agree(x, y) for x in own_a for y in own_b):
        return False
    if not shared:
        return bool(nickname_a) and nickname_a == nickname_b
    if shared <= _DIRECTION_WORDS:
        # Eastern Kentucky / Eastern Michigan. Elsewhere one side may be a brand
        # name: "Central Stags" are Central Districts.
        return bool(own_a & _SCHOOL_PLACES) and bool(own_b & _SCHOOL_PLACES)
    if shared <= _SHARED_BY_MANY_WORDS:
        return True
    return own_a <= _MANY_TEAMS_WORDS and own_b <= _MANY_TEAMS_WORDS


@lru_cache(maxsize=16384)
def _school_and_nickname(name: str) -> tuple[tuple[str, ...], str]:
    """``"South Dakota St Jackrabbits"`` -> ``(("south", "dakota", "state"), "jackrabbits")``.

    The nickname is cut only when it is one ESPN lists for a college team
    (:func:`~app.utils.team_short_name.school_label`); otherwise it stays with the
    words and the nickname is empty. A final "St" is State, any other is Saint.
    """
    whole = " ".join(normalize_name(name or "").split())
    school = school_label(whole) or ""
    words = _SCHOOL_WORD_RE.findall(school)
    if len(words) > 1 and words[-1] == "st":
        words[-1] = "state"
    words = ["saint" if w == "st" else w for w in words]
    return (
        tuple(
            _SCHOOL_WORD_FORMS.get(w, w)
            for w in words
            if w not in _INSTITUTION_TYPE_WORDS and w not in _MATCH_STOPWORDS
        ),
        whole[len(school):].strip(),
    )


def partial_school_name(name_a: str, name_b: str) -> bool:
    """Is one school's name only PART of the other's, so they are two schools? (#15647)

    ``South Dakota`` / ``South Dakota State Jackrabbits``, ``Kentucky`` /
    ``Eastern Kentucky``, ``Texas A&M`` / ``Texas A&M-Corpus Christi``: every word
    of the shorter school is in the longer one, and the longer one adds a word
    that names another school, or the two carry different college nicknames.

    REFUSES ONLY. It never says two names agree, and it is silent (False) when it
    has no evidence: the same nickname on both sides is one school written two
    ways (``McNeese Cowboys`` / ``McNeese State Cowboys``), and a word that is not
    a school word is a club's nickname (``Utah`` / ``Utah Mammoth``).
    """
    school_a, nickname_a = _school_and_nickname(name_a)
    school_b, nickname_b = _school_and_nickname(name_b)
    if len(school_a) > len(school_b):
        school_a, school_b = school_b, school_a
    base, longer = set(school_a), set(school_b)
    extra = longer - base
    if not base or not extra or not base <= longer:
        return False
    if nickname_a and nickname_a == nickname_b:
        return False
    if extra == {"state"} and school_a in _STATE_IS_OPTIONAL:
        return False
    if nickname_a and nickname_b:
        return True
    if school_b[: len(school_a) + 1] == (*school_a, "state"):
        return True
    if school_a in _ONE_WORD_SCHOOLS:
        return True
    return bool(base & _SCHOOL_PLACES) and bool(extra & _OTHER_SCHOOL_WORDS)


def names_match_one_team(name_a: str, name_b: str) -> bool:
    """:func:`names_match`, except that two names proven to be two teams do not match.

    For the rails that write one game's id, start or score onto a row found by
    name. `names_match` finds candidates, so it accepts ``South Dakota`` for ``South
    Dakota State`` (#15647) and ``Auburn Tigers`` for ``Clemson Tigers`` (#2046); a
    rail that then writes needs the two to be one team. Same answer as `names_match`
    for every pair neither rule can prove apart.
    """
    return (
        names_match(name_a, name_b)
        and not partial_school_name(name_a, name_b)
        and not two_teams_by_their_own_words(name_a, name_b)
    )


def shared_token_rivals(name_a: str, name_b: str) -> bool:
    """Do these two names share a token but name DIFFERENT clubs?

    #6215 / CERT-2881. `names_match` is a RECALL instrument — stage 3 accepts any
    pair with ≥0.5 token overlap — and that is right for finding a candidate and
    catastrophic for deciding an IDENTITY. Measured, all True today:

        names_match("Manchester United", "Manchester City")     -> True
        names_match("Real Madrid",       "Real Sociedad")       -> True
        names_match("New York Jets",     "New York Giants")     -> True
        names_match("Los Angeles Lakers","Los Angeles Clippers") -> True

    ...while the legitimate alias it is supposed to admit is refused:

        names_match("Inter Milan", "Internazionale")            -> False

    So on exactly the pairs that matter the house matcher is BACKWARDS, and a
    guard built on it accepts a cross-town rival's ESPN payload as this club's
    own identity. This is the refusal that sits in front of it.

    THE RULE. The two are rivals when they share at least one token AND each
    side keeps a distinctive token the other lacks — after discounting two kinds
    of non-difference: a token that is only the other's abbreviation or
    inflection (:func:`_token_stems_agree`), and a token naming an institution
    TYPE (:data:`_INSTITUTION_TYPE_WORDS`). `Manchester` is shared, `United` and
    `City` are both distinctive and unrelated ⇒ rivals. `Kansas` is shared,
    `State` and `St Wildcats` are related ⇒ not rivals.

    NO SHARED TOKEN ⇒ NOT RIVALS, and that is not an oversight. This predicate
    only ever REFUSES; it is a veto in front of a matcher, never a matcher. Two
    names with nothing in common are `names_match`'s question, not this one.

    ═══ MEASURED COST, 2026-09-14, and why both rails needed measuring ═══

    Holdout: 1,000 `teams` rows with an ESPN id and a location — i.e. rows that
    adopted an identity and are presumed legitimate.

    * **Writer rail** (`espn_helpers.espn_identity_corresponds`): 963 accepted
      today, 962 with this veto. The single row it costs is `Qarabag FK` wearing
      `Viking FK` — itself a borrowed identity, so the measured cost is zero.
    * **Repair rail** (`location_corresponds`): 938 called clean today, 919 with
      this veto. 🔴 **The naive form of this rule cost 86 rows here and would
      have been a destructive repair on real clubs** — `Kansas St Wildcats` vs
      `Kansas State`, `New York Red Bulls` vs `Red Bull New York`. Both relief
      clauses above exist because of that measurement, not by anticipation; the
      writer-rail number did NOT transfer, and assuming it would was the trap.

    Of the 19 rows the repair rail newly calls borrowed, 17 read as real defects
    on inspection (`Morehead State` wearing `Illinois State`, `Michigan State`
    wearing `Western Michigan`, `Wichita State` wearing `Oklahoma State`) — on a
    population with an ESPN id, which was supposed to be the clean one. Two are
    false: `Prairie View Panthers`/`Prairie View A&M` and
    `Sporting Lisbon`/`Sporting CP`. The repair is attended, plans before it
    applies and banks a restore, so an operator sees those two in the plan.

    ═══ EXPAND ABBREVIATIONS FIRST, OR THE VETO REFUSES A CLUB ITS OWN NAME ═══

    The veto reads the SAME SCALE as the matcher it sits in front of, so it runs
    `_expand_abbreviations` exactly as :func:`token_overlap_score` does. Without
    it the two functions tokenise differently and the veto calls `LA Clippers`
    and `Los Angeles Clippers` rivals — a club against itself.

    `_token_stems_agree` cannot stand in for the expansion, and that is
    STRUCTURAL rather than a gap in its word list: it relates ONE token to ONE
    token, while 15 of the city abbreviations expand into TWO (`la` ->
    `los angeles`, `kc` -> `kansas city`, `okc` -> `oklahoma city`, `tb` ->
    `tampa bay`, ...). No subsequence test can ever discount `la` against the
    PAIR `los`/`angeles`. Eight more are single-token but still out of its reach
    (`dc` -> `washington`, `jax` -> `jacksonville`, `st.` -> `state`), because an
    abbreviation is not required to be a subsequence of what it abbreviates.

    Measured on the pairs above: expanding costs NONE of the rivalries this
    function exists for — `Manchester United`/`Manchester City`,
    `Real Madrid`/`Real Sociedad`, `New York Jets`/`New York Giants`,
    `Lakers`/`Clippers` and the holdout's `Qarabag FK`/`Viking FK` all stay
    rivals, because expansion adds tokens to BOTH sides and each keeps a
    distinctive one. It only ever removes a false rivalry between two spellings
    of one club.

    KNOWN RESIDUE, so nobody reads this as complete: two clubs whose names share
    no token are invisible here (`Fluminense` wearing `Arsenal` is caught by
    `names_match` returning False, not by this); a rival pair distinguished only
    by an institution-type word would be missed by construction; and an
    abbreviation absent from both abbreviation maps is still read as a
    distinctive token, so `UMass Minutemen` and `Massachusetts Minutemen` remain
    false rivals here. The fix for that class is a map entry, not a looser rule.
    """
    tokens_a = set(_expand_abbreviations(normalize_name(name_a or "")).split())
    tokens_b = set(_expand_abbreviations(normalize_name(name_b or "")).split())
    if not tokens_a or not tokens_b or not (tokens_a & tokens_b):
        return False

    only_a, only_b = tokens_a - tokens_b, tokens_b - tokens_a

    def _distinctive(own, other):
        return [
            t
            for t in own
            if t not in _INSTITUTION_TYPE_WORDS
            and not any(_token_stems_agree(t, o) for o in other)
        ]

    return bool(_distinctive(only_a, only_b)) and bool(_distinctive(only_b, only_a))


def names_a_different_club(name_a: str, name_b: str) -> bool:
    """Do these two names POSITIVELY name different clubs?

    #7441. The two predicates above answer opposite halves of the question and
    neither answers it alone:

    * :func:`names_match` is a RECALL instrument. It reads True for
      ``Coventry City``/``Manchester City``, so "not a match" cannot be the
      whole test — it would wave through the exact pairs that matter.
    * :func:`shared_token_rivals` only ever fires on names that SHARE a token,
      and says so: *"no shared token ⇒ not rivals, and that is not an
      oversight."* So it reads False for ``Toronto Maple Leafs`` /
      ``Montreal Canadiens``, which are about as different as two clubs get.

    Together they cover both shapes: rivals catches the shared-token pairs the
    matcher over-accepts, and a failed match catches the pairs rivals declines
    to judge.

    POSITIVE EVIDENCE ONLY. A missing name on either side returns False — this
    is written for callers that REFUSE on True, and an absent name is not a
    reason to refuse, it is the absence of a reason. `not names_match(None, x)`
    is True, which is why the empty case is handled before either predicate is
    consulted rather than left to fall out of them.

    Residue is inherited, not new: a rival pair distinguished only by an
    institution-type word is invisible to both halves.
    """
    if not (name_a or "").strip() or not (name_b or "").strip():
        return False
    return shared_token_rivals(name_a, name_b) or not names_match(name_a, name_b)

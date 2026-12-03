"""Which competition the VENUE says a Polymarket game belongs to (#8636).

A Polymarket game event's slug begins with the venue's own league code —
``bun-moe-mai-2026-09-19`` is a Bundesliga game, ``clf-vfb-fch-2026-09-25`` is a
Club Friendly, ``vbeuro-ger2-bul2-2026-09-19`` is the Volleyball European
Championship. The vocabulary is Gamma's own ``GET /sports`` listing (469 codes,
read 2026-09-25), so this is the venue's structure, not a guess about it.

WHY THIS EXISTS. A Polymarket game market carries no ticker, so the create path
can only key it to the family catch-all (``soccer_other``), and #5576's
:func:`placeable_league_for_matchup` then relabels it with the league BOTH clubs
play in. Club membership is a fact about the clubs, not about the fixture:
Stuttgart and Heidenheim are both Bundesliga clubs, so their September club
friendly was filed as a Bundesliga game and served as the top Discover card,
"BUNDESLIGA · LIVE". Measured on production 2026-09-25 over every
Polymarket-created soccer row the placer moved out of ``soccer_other`` in the
last 60 days, read against each row's Gamma slug:

    44 placed   33 agree with the venue's code
                11 do not —
                   clf     Club Friendlies           -> Bundesliga       (the specimen)
                   fif     FIFA Friendlies           -> UEFA Nations League
                   vbeuro  Volleyball Euro Champ. x5 -> UEFA Nations League
                   u20wwc  FIFA U-20 Women's WC      -> UEFA Nations League
                   uwcl    UEFA Women's Champ. Lg.   -> UEFA Champions League
                   argcopa Copa Argentina            -> Argentina Primera División
                   col1    Colombia's Primera A      -> Copa Sudamericana

Outside soccer the same read found 62 placed rows (NPB, Liiga, EuroLeague, NBL)
and 0 disagreements, which is why the check is scoped to the soccer family: the
defect lives where one club plays in many competitions, and a refusal elsewhere
would spend correct placements to buy nothing.

THE MAP IS ONE-DIRECTIONAL AND EXACT. It lists, for each soccer league the
placer can land in (every soccer key ``teams`` holds clubs for), the venue codes
that ARE that league. A code is compared as a whole token: ``col`` is the UEFA
Conference League and ``col1`` is Colombia's Primera A, and a prefix test would
file the second as the first. A league with no entry here (the venue lists no
such competition — Frauen-Bundesliga, 3. Liga, UEFA World Cup qualifying) can
still be placed into when the market carries no code, and is refused when it
carries one: the venue named a competition and it was not this one.
"""

from __future__ import annotations

import re
from typing import Optional

#: The metadata key the Polymarket ingest stamps the Gamma event slug under,
#: on the parent row and on every decomposed sub-market (the sub-market is the
#: row an event is minted from — #6073).
POLYMARKET_EVENT_SLUG_KEY = "polymarket_event_slug"

#: ``<code>-<side>-<side>-YYYY-MM-DD``, optionally followed by a market suffix
#: (``-more-markets``, ``-total-corners``, ``-first-half-exact-score``). Futures
#: and questions (``bundesliga-2027-champion-…``, ``will-cristiano-…``) do not
#: have this shape and yield no code.
_GAME_SLUG = re.compile(r"^([a-z0-9]+)-[a-z0-9]+-[a-z0-9]+-\d{4}-\d{2}-\d{2}(?:-|$)")

#: Our soccer league key -> the Polymarket league codes that ARE that league.
#: Codes and names transcribed from Gamma ``GET /sports`` on 2026-09-25; keys are
#: every soccer league ``teams`` holds clubs for on that date. Two codes for one
#: league are the venue's own duplicates (``jap``/``j1100`` both "J1 League",
#: ``ire``/``irl1`` both "League of Ireland Premier Division").
POLYMARKET_LEAGUE_CODES: dict[str, frozenset[str]] = {
    "soccer_argentina_primera_division": frozenset({"arg"}),
    "soccer_australia_aleague": frozenset({"aus"}),
    "soccer_austria_bundesliga": frozenset({"aut"}),
    "soccer_belgium_first_div": frozenset({"bel1"}),
    "soccer_brazil_campeonato": frozenset({"bra"}),
    "soccer_brazil_serie_b": frozenset({"bra2"}),
    "soccer_chile_campeonato": frozenset({"chi1"}),
    "soccer_china_superleague": frozenset({"chi"}),
    "soccer_concacaf_leagues_cup": frozenset({"lec"}),
    "soccer_conmebol_copa_libertadores": frozenset({"lib"}),
    "soccer_conmebol_copa_sudamericana": frozenset({"sud"}),
    "soccer_denmark_superliga": frozenset({"den"}),
    "soccer_efl_champ": frozenset({"elc"}),
    "soccer_england_efl_cup": frozenset({"efl"}),
    "soccer_england_league1": frozenset({"el1"}),
    "soccer_england_league2": frozenset({"el2"}),
    "soccer_epl": frozenset({"epl"}),
    "soccer_fa_cup": frozenset({"efa"}),
    "soccer_fifa_world_cup": frozenset({"fifwc"}),
    "soccer_finland_veikkausliiga": frozenset({"fin1"}),
    "soccer_france_coupe_de_france": frozenset({"cde"}),
    "soccer_france_ligue_one": frozenset({"fl1"}),
    "soccer_france_ligue_two": frozenset({"fr2"}),
    "soccer_germany_bundesliga": frozenset({"bun"}),
    "soccer_germany_bundesliga2": frozenset({"bl2"}),
    "soccer_germany_dfb_pokal": frozenset({"dfb"}),
    "soccer_greece_super_league": frozenset({"gre1"}),
    "soccer_italy_coppa_italia": frozenset({"itc"}),
    "soccer_italy_serie_a": frozenset({"sea"}),
    "soccer_italy_serie_b": frozenset({"itsb"}),
    "soccer_japan_j_league": frozenset({"jap", "j1100"}),
    "soccer_korea_kleague1": frozenset({"kor"}),
    "soccer_league_of_ireland": frozenset({"ire", "irl1"}),
    "soccer_mexico_ligamx": frozenset({"mex"}),
    "soccer_netherlands_eredivisie": frozenset({"ere"}),
    "soccer_norway_eliteserien": frozenset({"nor"}),
    "soccer_poland_ekstraklasa": frozenset({"pol"}),
    "soccer_portugal_primeira_liga": frozenset({"por"}),
    "soccer_russia_premier_league": frozenset({"rus"}),
    "soccer_saudi_arabia_pro_league": frozenset({"spl"}),
    "soccer_spain_copa_del_rey": frozenset({"cdr"}),
    "soccer_spain_la_liga": frozenset({"lal"}),
    "soccer_spain_segunda_division": frozenset({"es2"}),
    "soccer_spl": frozenset({"scop"}),
    "soccer_sweden_allsvenskan": frozenset({"swe"}),
    "soccer_sweden_superettan": frozenset({"swe2"}),
    "soccer_switzerland_superleague": frozenset({"sui"}),
    "soccer_turkey_super_league": frozenset({"tur"}),
    # Qualifying rounds are listed under the competition's own code.
    "soccer_uefa_champs_league": frozenset({"ucl"}),
    "soccer_uefa_champs_league_qualification": frozenset({"ucl"}),
    "soccer_uefa_champs_league_women": frozenset({"uwcl"}),
    "soccer_uefa_europa_conference_league": frozenset({"col"}),
    "soccer_uefa_europa_league": frozenset({"uel"}),
    "soccer_uefa_nations_league": frozenset({"unl"}),
    "soccer_usa_mls": frozenset({"mls"}),
}


def polymarket_league_code(slug: object) -> Optional[str]:
    """The venue league code a Polymarket GAME slug starts with, or None."""
    if not isinstance(slug, str):
        return None
    match = _GAME_SLUG.match(slug.strip().lower())
    return match.group(1) if match else None


def venue_refuses_placement(
    market_metadata: object, placed_league: str
) -> Optional[str]:
    """The venue league code that contradicts placing a row in ``placed_league``.

    Returns the code when the market's own Polymarket slug names a competition
    that is not ``placed_league``; None when the venue agrees, when the league is
    outside the soccer family, or when there is no code to read (a Kalshi
    market, a futures slug, a row ingested before the slug was stamped). The
    no-code case fails OPEN on purpose — it is today's behaviour, and a guard
    that refused on absence would un-place every row the stamp has not reached.
    """
    if not placed_league or not placed_league.startswith("soccer_"):
        return None
    if not isinstance(market_metadata, dict):
        return None
    code = polymarket_league_code(market_metadata.get(POLYMARKET_EVENT_SLUG_KEY))
    if code is None:
        return None
    if code in POLYMARKET_LEAGUE_CODES.get(placed_league, frozenset()):
        return None
    return code


# ═══ The other direction: the venue NAMES the competition (#5576) ════════════
#
# Everything above reads the venue to REFUSE a placement the clubs proposed.
# This reads it to MAKE one, for the rows the clubs could not place.
#
# THE DEFECT. On 2026-09-27 60 Nations League fixtures for 09-27..10-06 sat on
# ``soccer_other`` and read "OTHER SOCCER" with letter tiles beside correctly
# placed games from the same round (Portugal v Norway 10-04 under Other Soccer,
# Denmark v Portugal 10-01 under UEFA Nations League). Every one carries a
# Polymarket ``unl-`` slug or a Kalshi ``KXUEFANLGAME`` leg. Measured with the
# placer's own reads, the clubs' answer failed three ways:
#
#   45  the clubs share only the Nations League, and #6392's season guard
#       refused it: the rows are minted ~13 days out, before any schedule-born
#       fixture sits within 3 days of the kickoff
#    9  the clubs share two competitions (Portugal and Norway are also World
#       Cup sides), so the "exactly one candidate" refusal fired
#    6  one side has a name ``teams`` does not carry ("Republic of Ireland",
#       "Bosnia and Herzegovina"), so the intersection was empty
#
# The venue answered all 60 the same way, from its own structure, for THIS
# fixture — which is what notice 40 puts first.

#: Kalshi GAME series whose ticker ``KALSHI_TICKER_TO_SPORT_KEY`` does not map,
#: read from Kalshi's own ``GET /series/<ticker>`` (2026-09-27): KXUEFANLGAME is
#: "UEFA Nations League Game", category Sports, tag Soccer.
#:
#: NOT added to the sport-key map, deliberately. That map also scopes which
#: event rows a Kalshi market may link to (``_find_matching_event``), so spelling
#: the league there changes linking for every open market of the series — a
#: separate change with its own blast radius. This map is read only by the
#: placement below, which can only ever relabel a catch-all row.
KALSHI_SERIES_LEAGUES: dict[str, str] = {
    "kxuefanlgame": "soccer_uefa_nations_league",
}


#: Non-soccer Polymarket game-slug codes that map unambiguously to one league
#: (#13036 and #14046: the women's and men's college basketball slugs). Separate from
#: :data:`POLYMARKET_LEAGUE_CODES` so the soccer-only refusal map stays scoped.
POLYMARKET_NON_SOCCER_LEAGUE_CODES: dict[str, str] = {
    "cbb": "basketball_ncaab",
    "cwbb": "basketball_wncaab",
}


def _league_for_polymarket_code(code: str) -> Optional[str]:
    """The ONE league whose venue codes include ``code``, else None.

    ``ucl`` is listed under both the Champions League and its qualifying
    rounds, so it names no single league and places nothing.
    """
    if code in POLYMARKET_NON_SOCCER_LEAGUE_CODES:
        return POLYMARKET_NON_SOCCER_LEAGUE_CODES[code]
    owners = [
        league for league, codes in POLYMARKET_LEAGUE_CODES.items() if code in codes
    ]
    return owners[0] if len(owners) == 1 else None


def venue_named_league(
    source: object, external_id: object, market_metadata: object
) -> Optional[str]:
    """The league the venue lists this market's fixture under, or None.

    Polymarket: the league code of the Gamma game slug. Kalshi: the game
    series of the ticker, when :data:`KALSHI_SERIES_LEAGUES` names it. None for
    anything else — a futures slug, an unmapped code, a friendly (``clf``/
    ``fif`` are deliberately no league), a row the slug stamp has not reached.
    """
    if source == "polymarket" and isinstance(market_metadata, dict):
        code = polymarket_league_code(market_metadata.get(POLYMARKET_EVENT_SLUG_KEY))
        return _league_for_polymarket_code(code) if code else None
    if source == "kalshi" and isinstance(external_id, str):
        series = external_id.split("-", 1)[0].strip().lower()
        return KALSHI_SERIES_LEAGUES.get(series)
    return None


# ═══ The venue names the SPORT (#9434) ═══════════════════════════════════════
#
# The matcher's wrong-sport gate reads a market's sport from its Kalshi ticker,
# then from ``llm_sport_category``. A Polymarket market has no ticker, so the
# LLM's guess decides — and it guesses from the title. "Cardinals vs. Giants" is
# two MLB clubs as well as two NFL clubs, so every Arizona Cardinals game is
# tagged ``baseball`` and the gate refuses the NFL row it names with both sides
# matched (receipt 7021681: Cardinals @ Giants, Oct 4, 70 markets unlinked).
# The slug said ``nfl-ari-nyg-2026-10-04`` all along. Measured 2026-09-28 over
# every open Polymarket game market with one of these codes: 74 NFL markets
# tagged baseball, 46 college-football markets tagged soccer/basketball/
# politics, and 0 linked markets whose event's sport contradicts the code.
#
#: Polymarket game-slug league code -> the sport family (the
#: ``LLM_CATEGORY_TO_SPORT_PREFIX`` value) its games belong to. Exact tokens
#: only, and only codes read on production game slugs: a family, never a league
#: key, so a market it covers faces exactly the gate a correctly tagged one does.
POLYMARKET_SPORT_FAMILY_CODES: dict[str, str] = {
    "nfl": "americanfootball",
    "cfb": "americanfootball",
    "mlb": "baseball",
    "nba": "basketball",
    "wnba": "basketball",
    "cbb": "basketball",
    "cwbb": "basketball",
    "nhl": "icehockey",
    "mls": "soccer",
}


def venue_named_sport_family(market_metadata: object) -> Optional[str]:
    """The sport family a Polymarket GAME slug's league code names, or None.

    None for no metadata, no slug, a futures/question slug, or a code outside
    :data:`POLYMARKET_SPORT_FAMILY_CODES` — every such market keeps today's
    ticker-then-LLM answer.
    """
    if not isinstance(market_metadata, dict):
        return None
    code = polymarket_league_code(market_metadata.get(POLYMARKET_EVENT_SLUG_KEY))
    return POLYMARKET_SPORT_FAMILY_CODES.get(code) if code else None

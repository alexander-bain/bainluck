"""
Prediction market → Event matching for game-level win probability.

Detects game-level binary markets from Kalshi/Polymarket (e.g., "Will Warriors
beat Celtics?" or "Boston at Golden State") and matches them to Event records.
When matched, the prediction market's probability is written to win_prob_snapshots
so it appears as a trend line on the OddsChart alongside sportsbooks, ESPN, etc.
"""

from functools import lru_cache
import re
import logging
from typing import Any, Optional
from datetime import datetime, timedelta, timezone

from app.utils.name_normalization import (
    _MATCH_STOPWORDS,
    expand_city_abbreviations,
    expand_trailing_state_abbrev as _expand_trailing_state_abbrev,
    normalize_name as _normalize_name,
    normalize_team_name_for_matching,
)
from app.utils.sport_keys import (
    KALSHI_GAME_TICKER_PREFIXES as _KALSHI_GAME_TICKER_PREFIXES,
    KALSHI_TICKER_TO_SPORT_KEY as _TICKER_TO_SPORT_PREFIX,
    LLM_CATEGORY_TO_SPORT_PREFIX as _SPORT_CATEGORY_TO_KEY_PREFIX,
    get_sport_key_from_ticker as get_sport_prefix_from_ticker,
    is_kalshi_game_level_ticker,
    is_kalshi_shadowed_futures_ticker,
)

logger = logging.getLogger(__name__)

# #13834: one school, two spellings of its state. Our rows print "Hawai'i Rainbow
# Warriors" (ESPN and the sportsbook feed), Kalshi and Polymarket print "Hawaii",
# and the two words share no token. So the two-team check refused both venues'
# markets for every Hawai'i home game and its page said it had none.
#
# ONE WORD, not a rule about apostrophes: with every apostrophe dropped, "Queen's
# Park" reads as the start of "Queens Park Rangers". Hawai'i Hilo and Hawai'i
# Pacific are other schools and keep the mark, so "Hawaii" still does not reach them.
_HAWAII_RE = re.compile(r"\bhawai'i\b(?![\s-]+(?:hilo|pacific)\b)")


def _normalize_for_matching(name: str) -> str:
    """The shared name form, with "Hawai'i" read as "Hawaii" (#13834).

    HERE and not in ``name_normalization``, because this module only asks whether a
    venue's market is about one of our games. The repair that writes a final score
    reads the shared form, and a spelling list is not the proof it needs (#10599).
    """
    return _HAWAII_RE.sub("hawaii", normalize_team_name_for_matching(name))


# ── Win-prob blend eligibility ───────────────────────────────────────────────
# A5 (#1024): which Kalshi tickers carry a two-sided WINNER line whose YES
# probability belongs in an event's win_probability_sources blend.
#
# Team sports encode the game-winner as a ``…game`` ticker (kxnbagame, kxmlbgame,
# …). Combat sports (UFC/boxing) encode the bout-winner as a dedicated FIGHT
# ticker; every other ticker on the card (method / rounds / distance / occurrence,
# and spreads/totals) is a PROP that is correctly linked for display but must NOT
# contribute to the probability time-series. So the blend admits ``…game`` OR a
# combat fight-winner prefix, and nothing else.
COMBAT_FIGHT_WINNER_PREFIXES = frozenset({"kxufcfight", "kxboxing"})

# Tennis is the THIRD shape of this same bug, and it was the one still open.
# Racquet sports encode the match-winner as a ``…match`` ticker (kxatpmatch,
# kxwtamatch, kxatpchallengermatch) or a ``…doubles`` ticker for pairs — none of
# which end in ``game``, so every one of them was excluded exactly the way the
# combat bouts were before #1024. Measured on production 2026-09-01 across a
# 3-day window of linked Kalshi markets: `kxatpmatch` 89 linked events, `kxwtamatch`
# 88, `kxatpchallengermatch` 75 — and **zero** of the 265 carried a `kalshi` key in
# `win_probability_sources`. Every ``…game`` prefix in the same census sat at
# near-parity (kxmlbgame 77/77, kxcs2game 114/118, kxufcfight 31/31).
#
# The cost was not one missing source. `betting` is the only other source tennis
# has (no ESPN model, no stat_model), so an empty `kalshi` key left
# `win_prob_history` completely empty, which left `len(agg_sources) == 1`, which
# is the gate in `routes/events.py` that refuses to compute `aggregate_line`.
# Result: on all 14 live US Open matches the chart had no source lines and no
# Bain Luck line at all, and three of them rendered a literally blank chart.
# That is Alex's "our probability graphs don't update".
#
# ENUMERATED, NOT SUFFIXED, and that is load-bearing: `prefix.endswith("match")`
# would also admit ``kxatpexactmatch`` / ``kxwtaexactmatch`` — the six-outcome
# EXACT SCORE field market, which is a prop, not a moneyline. Same trap for the
# set-winner line (``kxatpsetwinner``), which carries the identical two player
# names as the match winner and would read as a moneyline to every downstream
# check. The winner line has to be named.
TENNIS_MATCH_WINNER_PREFIXES = frozenset({
    "kxatpmatch",
    "kxwtamatch",
    "kxatpchallengermatch",
    "kxwtachallengermatch",
    "kxatpdoubles",
    "kxwtadoubles",
    "kxatpchallengerdoubles",
    "kxwtachallengerdoubles",
    # #8722: the Laver Cup is its own pair of Kalshi series, not a tour one, so
    # every Laver Cup row carried an empty blend and the hero read "No price yet"
    # beside a linked 54/46 market (15318449, 2026-09-25). Kalshi's Sports index
    # lists three Laver Cup series; the third, ``kxlavercup``, is the TEAM
    # outright and stays out — it is not a match.
    "kxlavercupmatch",
    "kxlavercupdoublesmatch",
    # #10507: the ITF women's match winner. `tasks/kalshi.py` does not ingest
    # ITF as a game family, but a Polymarket ITF group still mints the event and
    # Phase 1 links the Kalshi winner to it by ticker — and this set then refused
    # it every cycle, so `linked_unsourced` stayed RED with a priced 75/25 market
    # attached (KXITFWMATCH-26OCT05KABTOR on 15324729, W35 Seville, 2026-10-05).
    # Only the women's winner was admitted then: the men's (``kxitfmatch``) and
    # both ITF doubles series were out by SCOPE, not by nature — adding one is
    # its own change with its own specimen.
    "kxitfwmatch",
    # #10523: the ITF men's match winner, with its own specimen. Same shape,
    # same writer refusal: KXITFMATCH-26OCT05SURSHA (market 64221504, M25
    # Kigali) linked by `pass1_ticker`, priced 65.5/34.5, and event 15324991's
    # blend held `polymarket` only. Both ITF doubles series stay out by scope.
    "kxitfmatch",
})

# #2460 — the FOURTH shape of the same bug. Cricket and darts also spell the
# winner line ``…match``, so a linked, priced Kalshi winner wrote nothing into
# the blend of its own match page: the tennis failure, on sports nobody had
# listed yet.
#
# ENUMERATED for the reason tennis is, and each one READ AT THE VENUE rather
# than off its letters (Kalshi public API, ``/markets?series_ticker=…``,
# 2026-12-23). In all five, one event lists ONE BINARY LEG PER SIDE ("If <side>
# wins the <A> vs <B> … match") and no third leg. A cricket tie or no-result
# pays both legs half, which is what two sides of one blend can carry.
OTHER_MATCH_WINNER_PREFIXES = frozenset({
    "kxt20match",    # men's T20 cricket
    "kxwt20match",   # women's T20 cricket
    "kxodimatch",    # men's one-day cricket
    "kxwodimatch",   # women's one-day cricket
    "kxdartsmatch",  # darts
})

# The other half of the same decision: every Kalshi prefix this repo names that
# ends in ``match`` or ``fight`` and is deliberately NOT a winner line. The
# guard in `tests/test_winner_prefixes_outside_tennis_2460.py` holds the series
# registry to these lists — a registered prefix with either suffix is a declared
# winner or is named here — so the next one cannot be left out in silence.
# Moving a prefix up is its own change: read its markets at the venue first.
MATCH_OR_FIGHT_PREFIXES_KEPT_OUT_OF_THE_BLEND = frozenset({
    # PROPS: the exact set score (see TENNIS_MATCH_WINNER_PREFIXES above).
    "kxatpexactmatch", "kxwtaexactmatch",
    # THREE-WAY, read the same morning: a French Top 14 rugby match lists a
    # ``-TIE`` leg beside the two clubs. A draw-bearing series is a different
    # admission from the two-sided ones above and was not made here.
    "kxrugbyfra14match",
    # NOT VERIFIED — read on 2026-12-23, and the venue listed no markets. The NRL
    # is out of season; the KXBOXINGFIGHT series exists ("Boxing fight winner")
    # but listed none, and the bout winner we hold is ``kxboxing``, admitted above.
    "kxrugbynrlmatch", "kxboxingfight", "kxchessmatch", "kxsquashmatch",
    "kxvolleyballmatch",
    # NOT VERIFIED — ``…match`` series named in this repo's tests and fixtures
    # whose markets were not read for this change. Rugby and multi-day cricket
    # can be drawn, so do not assume two sides.
    "kxcricketodimatch", "kxcplmatch", "kxtestmatch",
    "kxwtestmatch", "kxcrickettestmatch", "kxcountychampmatch", "kxsshieldmatch",
    "kxrugbyeslmatch", "kxrugbymlrmatch", "kxsixnationsmatch",
    "kxttelitematch", "kxttstarmatch", "kxpplmatch",
    "kxncaawvmatch", "kxtglmatch", "kxpickleballmatch",
    "kxwrestlingmatch", "kxmixeddoublesmatch", "kxdaviscupmatch", "kxprescupmatch",
})


# ── Q453: the one LLM category that may not invent an event ──────────────────
# `llm_sport_category` is a per-market guess over a closed vocabulary in which
# ``football`` means AMERICAN football and ``soccer`` means soccer. Everywhere
# outside the US the word means the other sport, so ``football`` is the one
# category whose errors are systematic rather than random — and the auto-creator
# spends them minting events.
#
# Measured on production 2026-08-30: every one of the 25 newest
# `americanfootball_other` events is a soccer match (NCAA men's soccer, KNVB
# Cup, Slovak Cup, Serie C, Argentine Primera Nacional, English non-league), and
# NO Kalshi ticker prefix maps to `americanfootball_other` at all — the bucket is
# populated exclusively by this fallback, and it is wrong essentially always.
#
# The refusal is narrow by construction, because the ticker is consulted FIRST:
# of the 80 live series the LLM calls ``football``, 55 are ticker-mapped
# (1,275 markets, every one real NFL/NCAAF) and are untouched by this rule. The
# 25 that are not mapped are either soccer, or NFL/NCAAF season markets whose
# matchup-shaped names ("Will Ole Miss beat LSU?") were minting DUPLICATES of
# real Odds-API games in `_other` — laundering past the
# `_ODDS_API_COVERED_PREFIXES` refusal below, which only knows the covered keys
# themselves. Specimen: events 15297604/15297605, both created 2026-08-30
# 09:36Z as twins of the real `americanfootball_ncaaf` event 14792803.
#
# So: refuse. A market whose only evidence of sport is the word ``football``
# does not get to create an event. It stays unlinked, which is strictly better
# than a wrong-sport row a user can see (cf. Q435 — a prop may not invent the
# match). A league we genuinely want gets a ticker mapping in `sport_keys.py`,
# which is the declared single source of truth for ticker → sport.
LLM_CATEGORIES_THAT_MAY_NOT_CREATE_EVENTS = frozenset({"football"})


# #7739 — WHICH SIDE OF "A vs. B" POLYMARKET NAMES FIRST, AND WHY IT IS A LIST
# OF LEAGUES RATHER THAN A RULE.
#
# `_create_event_from_prediction_market` stamps `home_team_name=team_a`, i.e.
# the club Polymarket names FIRST. Measured against ESPN's explicit `homeAway`
# on 2026-09-22 (`artifacts-lane1-591/measure_pm_orientation.py` and its soccer
# twin — venue-side reads on both sides, no table of ours in the loop):
#
#     WNBA + NHL      87 fixtures    87 AWAY-first     0 HOME-first
#     soccer          34 fixtures     0 AWAY-first    34 HOME-first
#
# The one apparent NHL exception, `nhl-ott-mon-2026-09-26`, is ESPN carrying a
# split-squad home-and-home as two fixtures at the same minute; the join could
# not tell them apart, and the Polymarket slug matches the other one.
#
# So there is NO single convention to encode. Polymarket mirrors each sport's
# own listing habit: US leagues list the visitor first ("Toronto Tempo vs.
# Connecticut Sun" is Toronto AT Connecticut), world football lists the host
# first. `team_a` is therefore RIGHT for soccer and European club basketball and
# WRONG for the US leagues, and a blanket flip would break the larger half.
#
# THE KEY IS A RESOLVED LEAGUE, NOT A SPORT FAMILY. `basketball_other` looks
# like the bucket to flip and is not: read 2026-09-22, its Polymarket-minted
# rows are overwhelmingly Lithuanian, Serbian, Italian, German and Spanish club
# basketball, which lists the host first like the football around it. Only a
# league resolved from the CLUBS (`placeable_league_for_matchup` /
# `covered_league_for_matchup`, both of which answer off `teams` and
# `team_identity_mapping`) separates the WNBA from the Basketball Champions
# League. `llm_sport_category` is not that key either — it is contaminated
# (#7900 has chess and a bridge-building contest reading `football`).
#
# MEASURED LEAGUES ONLY. NBA, NFL and MLB almost certainly belong here — the
# habit is the same across US sport — but on 2026-09-22 the venue listed no
# in-window NBA or NFL fixture and no MLB fixture the join could reach, so they
# are NOT in this set. Adding one is a measurement, not a guess: re-run the
# script above when that league's slate is live and append it with its counts.
#
# 🔴 WHY NOTHING ON THE MINT PATH CALLS THIS, AND WHY THAT IS THE CORRECT
# ANSWER RATHER THAN AN OMISSION. The obvious use is to swap the two names in
# `_create_event_from_prediction_market` before it stamps `home_team_name`. That
# branch is UNREACHABLE for every league in this set. All three keys are
# covered by `ODDS_API_COVERED_PREFIXES` (`icehockey_nhl_preseason` by prefix),
# and `covered_league_for_matchup` refuses the mint outright a few lines above
# the stamp — so a fixture whose clubs resolve well enough to name its league
# never reaches the stamp at all, and one whose clubs do NOT resolve has no
# league to test. The rows this ship repairs exist precisely because they fell
# in the second group: the WNBA specimen (15310072) predates that refusal, and
# the NHL rows are titled with bare nicknames ("Capitals vs. Hurricanes") that
# `teams` cannot resolve.
#
# A flip wired into the mint path would therefore have passed CI, read as a
# fix, and moved nothing — so this knowledge is applied where it can act: the
# repair in `backend/scripts/repair_polymarket_event_orientation.py`, as the
# SECOND signal beside ESPN's own `homeAway`. Making the nickname rows resolve
# is a real and separate ship — and note it does not want a flip either, it
# wants that same refusal, because a resolvable NHL fixture is a twin of one
# the schedule already carries (#2693).
POLYMARKET_AWAY_FIRST_LEAGUES = frozenset({
    "basketball_wnba",
    "icehockey_nhl",
    "icehockey_nhl_preseason",
})


def polymarket_lists_away_first(league: Optional[str]) -> bool:
    """Whether Polymarket names the AWAY club first for ``league``. #7739.

    ``league`` is a resolved league key, never a catch-all: an unresolved or
    ``<prefix>_other`` key returns False, so the orientation we already store
    stands. Fail-closed is the right default here because the unmeasured
    population is dominated by world football, where naming the first club as
    the host is CORRECT — a flip on doubt would manufacture the defect it is
    meant to remove.
    """
    return bool(league) and league in POLYMARKET_AWAY_FIRST_LEAGUES


def orient_matchup_for_venue(
    source: Optional[str], league: Optional[str], team_a: str, team_b: str,
) -> tuple[str, str]:
    """``(home, away)`` for a game minted from a prediction market. #7739.

    Identity outside the measured Polymarket leagues, which is every Kalshi
    market (its titles and tickers are a separate convention this ship did not
    measure) and every league not in :data:`POLYMARKET_AWAY_FIRST_LEAGUES`.
    """
    if source == "polymarket" and polymarket_lists_away_first(league):
        return team_b, team_a
    return team_a, team_b


def auto_create_sport_key_from_category(
    llm_sport_category: Optional[str],
) -> Optional[str]:
    """Sport key for an auto-created event when the ticker gave us nothing.

    Returns an ``<prefix>_other`` sport key, or ``None`` when the category is
    absent, unknown, or one the LLM is not trusted to create events from
    (see :data:`LLM_CATEGORIES_THAT_MAY_NOT_CREATE_EVENTS`).
    """
    if not llm_sport_category:
        return None
    category = llm_sport_category.strip().lower()
    if category in LLM_CATEGORIES_THAT_MAY_NOT_CREATE_EVENTS:
        return None
    prefix = _SPORT_CATEGORY_TO_KEY_PREFIX.get(category)
    if not prefix:
        return None
    return f"{prefix}_other"


def _ticker_prefix(external_id: Optional[str]) -> str:
    """Lowercased ticker prefix (the token before the first ``-``)."""
    return (external_id or "").lower().split("-", 1)[0]


def is_combat_fight_ticker(external_id: Optional[str]) -> bool:
    """True for a combat-sport FIGHT-WINNER ticker (a UFC/boxing bout moneyline).

    Excludes the card's prop tickers (kxufcmof / kxufcrounds / kxufcdistance /
    kxufcvicround / kxufcmov, and their boxing analogues), which share the card
    date-token but are not the bout winner line.
    """
    return _ticker_prefix(external_id) in COMBAT_FIGHT_WINNER_PREFIXES


def feeds_win_prob_blend(external_id: Optional[str]) -> bool:
    """Whether a Kalshi ticker's YES probability should write into the event
    ``win_probability_sources`` blend.

    Admits team-sport game winners (prefix ends in ``game``), combat fight
    winners (``kxufcfight`` / ``kxboxing``) and racquet-sport match winners
    (``kxatpmatch`` / ``kxwtamatch`` / challenger + doubles variants, Laver Cup,
    ITF singles ``kxitfwmatch`` / ``kxitfmatch``), and the two-sided cricket and
    darts match winners in ``OTHER_MATCH_WINNER_PREFIXES`` (#2460). Everything
    else — spreads, totals, player props, set winners, exact scores,
    method/round/distance combat props — is excluded. Replaces the old
    ``prefix.endswith("game")`` heuristic, which silently dropped every combat
    bout, and then every tennis match, for the same reason: their tickers don't
    end in ``game``.
    """
    prefix = _ticker_prefix(external_id)
    return (
        prefix.endswith("game")
        or prefix in COMBAT_FIGHT_WINNER_PREFIXES
        or prefix in TENNIS_MATCH_WINNER_PREFIXES
        or prefix in OTHER_MATCH_WINNER_PREFIXES
    )


# ── Game-level market detection ──────────────────────────────────────────────

# "Team A at/vs/v/@ Team B" (bare matchup without stat — no colon separator)
# Case-insensitive to handle various capitalizations
# Includes / for doubles tennis (e.g., "Schnaitter/Wallner vs Glinka/Sakellaridis")
# Includes & for the land-grant and colonial colleges — "Alabama A&M vs Howard",
# "William & Mary vs Villanova". Every other matchup pattern in this module
# reads its team names with a bare `.+?`; these two carry an explicit character
# class, so they were the only two that could refuse a character, and `&` is the
# one real team names use. The separator alternation is unchanged, so `&` can
# only ever land INSIDE a team name, never between two of them.
_BARE_MATCHUP_RE = re.compile(
    r'^([\w][\w\s.\'\-()/&]+?)\s+(?:at|vs\.?|v\.?|@)\s+([\w][\w\s.\'\-()/&]+?)$',
    re.IGNORECASE,
)

# "Team A - Team B" (dash/hyphen separator, common in European sports)
_DASH_MATCHUP_RE = re.compile(
    r'^([\w][\w\s.\'\-()&]{2,}?)\s+[-–—]\s+([\w][\w\s.\'\-()&]{2,}?)$',
    re.IGNORECASE,
)

# NOTE (#2335, resolved against master 2026-09-06): this branch carried two more
# substrates here and both are superseded by master's #3026, which landed after
# the branch was cut.
#
#  * A `_BARE_MATCHUP_STRONG_RE` that preferred `vs`/`v`/`@` over `at`, so
#    "University at Albany vs Buffalo" read as ("University at Albany",
#    "Buffalo") rather than ("University", "Albany vs Buffalo"). It also made
#    "Announcers at Duke vs Virginia" read as ("Announcers at Duke",
#    "Virginia") — a clean-looking two-team game — which is precisely the
#    164-event EMBEDDED MATCHUP shape #3026 exists to refuse, and #3026 refuses
#    it by reading the parse. A better parse of one name silently un-refused
#    274 rows.
#  * A three-way refusal, because once `&` is admitted "Bitcoin vs. Gold vs.
#    S&P 500 in 2026" parses. `question_refusal_reason` already refuses it, and
#    every other three-way name, with "away name '…' contains a whole matchup,
#    so it is not a competitor" — at the MINT, which is where #3026 argues the
#    refusal belongs precisely so it does not change what LINKS.
#
# So the parse is left exactly as master has it. "University at Albany" still
# does not reach its own game; that is a real defect, it predates this branch,
# and it is filed rather than fixed by a parse preference that costs #3026.
# #9873: a name that ENDS in the initial "V" — Kalshi's "Tokyo V" (Tokyo Verdy),
# "Geerts / Prashanth V" — sits right before the real " vs ". Both matchup
# patterns match case-insensitively and read their first side lazily, so the
# split lands on that initial: "Tokyo V vs Kobe" -> ("Tokyo", "vs Kobe").
# Production: 16 rows minted with a side name that starts with a separator word,
# 13 of them Tokyo Verdy home games, since March.
#
# The fix reads the parse and does not choose between separators (that choice
# is what #3026 turned down — see the note above). A second side that STARTS
# with a strong separator ("vs", "at", "@") after a weak "v" split can only
# mean the split landed inside the first name, so the "v" goes back onto that
# name. The two directions it must not touch:
#   * a strong split whose second side starts with "V " is a real name
#     ("Tokyo vs V Varen"): the first separator was not "v", so nothing moves;
#   * #3026's embedded matchup ("Announcers at Duke vs Virginia") has no
#     separator at the start of its second side, so it parses exactly as before.
_WEAK_V_SEPARATOR_RE = re.compile(r'^v\.?$', re.IGNORECASE)
_LEADING_STRONG_SEPARATOR_RE = re.compile(r'^(?:vs\.?|at|@)\s+(\S.*)$', re.IGNORECASE | re.DOTALL)


def _restore_name_final_initial_v(name: str, m: "re.Match[str]"):
    """``(team_a, team_b)`` from a two-sided matchup match, the initial V restored. #9873."""
    team_a = m.group(1).strip()
    team_b = m.group(2).strip()
    separator = name[m.end(1):m.start(2)].strip()
    if _WEAK_V_SEPARATOR_RE.match(separator):
        rest = _LEADING_STRONG_SEPARATOR_RE.match(team_b)
        if rest:
            return name[:m.start(2)].strip(), rest.group(1).strip()
    return team_a, team_b


# "Will (the) Team A beat/win against Team B?"
_WILL_BEAT_RE = re.compile(
    r'^Will\s+(?:the\s+)?(.+?)\s+(?:beat|defeat|win\s+against)\s+(?:the\s+)?(.+?)\??$',
    re.IGNORECASE,
)

# "Team A to beat/defeat Team B"
_TO_BEAT_RE = re.compile(
    r'^(.+?)\s+to\s+(?:beat|defeat)\s+(?:the\s+)?(.+?)\??$',
    re.IGNORECASE,
)

# "Will (the) Team A win?" (single team, game context implied)
_WILL_WIN_RE = re.compile(
    r'^Will\s+(?:the\s+)?(.+?)\s+win\??$',
    re.IGNORECASE,
)

# "Will (the) Team A win against/over (the) Team B?"
_WILL_WIN_AGAINST_RE = re.compile(
    r'^Will\s+(?:the\s+)?(.+?)\s+win\s+(?:against|over)\s+(?:the\s+)?(.+?)\??$',
    re.IGNORECASE,
)

# Game prop pattern (Team at Team: Stat) — NOT a moneyline market
_GAME_PROP_RE = re.compile(
    r'^(.+?)\s+(?:at|vs\.?|v\.?|@)\s+(.+?):\s+(.+)$', re.IGNORECASE,
)

# Game prop with dash separator (Team - Team: Stat)
_DASH_PROP_RE = re.compile(
    r'^(.+?)\s+[-–—]\s+(.+?):\s+(.+)$', re.IGNORECASE,
)

# Category prefix pattern: "NBA:", "Pro Men's Basketball:", "Football:" etc.
# Kalshi often prefixes game titles with the category, e.g., "NBA: Warriors vs Celtics"
#
# Handles:
#   - League abbreviations: "NBA:", "NFL:", "NHL:", "MLB:", etc.
#   - Pro/Professional variants: "Pro Men's Basketball:", "Professional Basketball Game:", etc.
#   - College: "College Football:", "College Basketball:", etc.
#   - Bare sport names: "Basketball:", "Football:", "Hockey:", etc.
#   - Sport + Game/Match: "Basketball Game:", "Football Match:", etc.
_CATEGORY_PREFIX_RE = re.compile(
    r'^(?:'
    # League abbreviations (no dash-suffix support needed for these)
    r'NBA|NFL|NHL|MLB|MLS|WNBA|NCAAB?|NCAAF?|EPL|Ligue 1'
    r'|'
    # "Pro/Professional [Men's/Women's] <sport> [Game/Match]"
    # Matches: "Pro Men's Basketball", "Professional Basketball Game",
    #          "Professional Men's Hockey", "Pro Women's Soccer Match"
    r'(?:Pro(?:fessional)?)\s+[^:]{2,40}'
    r'|'
    # "College <sport> [Game/Match]"
    # Matches: "College Football", "College Basketball Game"
    r'College\s+[^:]{2,30}'
    r'|'
    # Bare sport names with optional "Game/Match"
    # Matches: "Basketball:", "Football Game:", "Hockey Match:"
    r'(?:Ice\s+Hockey|Basketball|Football|Hockey|Baseball|Soccer|Tennis|Golf|Boxing|MMA)'
    r'(?:\s+(?:Game|Match))?'
    r'|'
    # Olympics prefixes
    # Matches: "Winter Games 2026:", "Winter Olympics:", "Olympics:", "Summer Games 2028:"
    r'(?:Winter|Summer)\s+(?:Games|Olympics)(?:\s+\d{4})?'
    r'|Olympics(?:\s+\d{4})?'
    r'|'
    # Polymarket league names and competition names
    # Matches: "Six Nations:", "Super Rugby Pacific:", "United Rugby Championship:",
    #          "Champions League:", "Copa Libertadores:", "A-League:", "UFC 326:",
    #          "Serie A - Round 24:", "La Liga - Matchday 25:"
    r'(?:La Liga|Serie A|Bundesliga|Six Nations|Super Rugby\s*\w*|United Rugby Championship'
    r'|Champions League|Europa League|Copa (?:Libertadores|America|del Rey)'
    r'|A-League|J[.-]?League|K[.-]?League|Indian Super League'
    r'|Eredivisie|Primeira Liga|Scottish Premiership|Belgian Pro League'
    r'|Super Lig|Allsvenskan|Eliteserien'
    r'|UFC\s*\d*|Bellator\s*\d*|PFL\s*\d*|ONE\s*\d*'
    r'|(?:ATP|WTA)\s+[\w\s\-\.]+?(?=\s*:)'  # "ATP French Open:", "WTA Madrid Open:", etc.
    r'|ATP|WTA|Grand Slam|Australian Open|French Open|Wimbledon|US Open'
    r'|(?:ITF|Challenger)\s+[\w\s\-\.]+?(?=\s*:)'  # "ITF Messina:", "Challenger Parma:", etc.
    r'|Roland Garros'
    # #8722: Polymarket titles every Laver Cup match "Laver Cup: A vs B" /
    # "Laver Cup (Doubles): A/B vs C/D". Unstripped, the match-winner market is
    # not game-level, so a doubles group (which carries no prop to mint from)
    # never produced a row at the venue's hour and Kalshi's expiration-timed
    # row stood alone. "2026 Laver Cup: Winner" leads with the year and stays out.
    r'|Laver Cup'
    r'|[\w][\w\s\-\.]*?\s+(?:Open|Classic|Masters|Championships?|International|Invitational)(?=\s*:)'  # "Stuttgart Open:", "Cincinnati Masters:", etc.
    # #8722: ANY tournament name the draw label follows — "Hangzhou Open
    # (Doubles):", "Genoa 2 (Doubles):", "St. Tropez (Doubles):". The label is
    # the anchor: Polymarket writes it only on a draw's match titles, and the
    # "Open" branch above cannot see it (its lookahead wants the colon at once).
    # Unstripped, ~900 doubles match-winner markets in 30 days read not
    # game-level — every one outside the US Open — so none reached the row
    # Kalshi or their own props made.
    r'|[\w][\w\s\-\.,\']*?(?=\s*\((?:Doubles|Singles|Mixed(?:\s+Doubles)?)\)\s*:)'
    r'|PGA|LIV Golf|DP World Tour'
    r'|Formula\s*1|F1|NASCAR|IndyCar'
    r'|Cricket|IPL|Big Bash|The Ashes'
    r'|Rugby|Top\s*14|Premiership Rugby'
    r')'
    r'(?:\s*-\s*[^:]{1,30})?'  # Optional suffix like "- Round 24", "- Matchday 25"
    # THE DRAW QUALIFIER, and it is written AFTER the tournament, not before.
    # The branch above handles tour-FIRST ("ATP French Open:", "WTA Madrid
    # Open:"); Polymarket spells the same tournament tour-LAST — "US Open ATP:",
    # "US Open WTA (Doubles):", "US Open, Qualification ATP:". Without this the
    # prefix never strips, `_extract_matchup_impl` is handed the whole string,
    # and it returns None — so the Polymarket MATCH-WINNER market (the only one
    # carrying the win-prob series) cannot be oriented at all and the event's
    # Polymarket curve stays blank. Measured 2026-09-02: 188 main-draw US Open
    # match-winner markets, every one of them unparseable for this reason.
    # Deliberately anchored to the tournament alternatives above rather than made
    # free-standing: a prop prefix ("Set 1 Winner:", "Game Handicap:") reaches
    # none of these branches and must keep failing to parse.
    r'(?:,?\s+(?:Qualification|Qualifying))?'
    r'(?:\s+(?:ATP|WTA)\b)?'
    r'(?:\s*\((?:Doubles|Singles|Mixed(?:\s+Doubles)?)\))?'
    r')\s*:\s*',
    re.IGNORECASE,
)


def _strip_category_prefix(market_name: str) -> str:
    """
    Strip category prefixes like "NBA:", "Professional Basketball Game:" from market names.

    Kalshi often prefixes event titles with the sport/league category.
    This normalizes to just the matchup portion for pattern matching.
    """
    return _CATEGORY_PREFIX_RE.sub("", market_name).strip()


# Polymarket container suffixes appended to a game's event title on the
# decomposed sub-market rows (gotcha #18). "A vs. B - More Markets" and
# "A vs. B - Player Props" both bury the second team in the suffix
# ("Chicago White Sox - Player Props") so extract_matchup mis-reads team_b and
# the participant grammar can't resolve it to the event's team entity. Strip the
# container label BEFORE matchup extraction so the recovered matchup_title (and
# thus the resolution-engine participants) is the clean "A vs. B" (#1021).
#
# This branch originally ALSO stripped the five big Polymarket sub-market
# labels here — "- Exact Score", "- First Team to Score", "- Second Half
# Result", "- Halftime Result", "- Total Corners" — to stop auto-create
# stamping one of them as the away team's name. Master answers the same failure
# the other way and got there first: #2871's `is_derivative_market_name` refuses
# such a row as evidence of a game instead of sanitising it into one, and
# deliberately LEAVES the suffix on the parsed name because
# `_MATCHUP_NON_GAME_KEYWORDS` reads "winner" out of it to keep a period market
# out of a full-game blend. Stripping it here would silently defeat that rule
# and did regress golden pair 59683704 ("AEK vs. OFI - Total Corners").
# Refusing a derivative beats cleaning one; the strip was dropped, not lost.
_MORE_MARKETS_RE = re.compile(
    r'\s*-\s*(?:More Markets|Player Props)\s*$', re.IGNORECASE
)

# Derivative-market suffix after a DASH (#2871). The colon form
# ("Team A vs Team B: Points") is already handled by _GAME_PROP_RE, which drops
# the stat. Polymarket uses a dash instead — "Team A vs. Team B - Exact Score" —
# and extract_matchup splits on " vs. ", so the market type stays glued to
# team_b and _create_event_from_prediction_market stamps it as the away team's
# name. One real fixture then mints one bogus event per prop type: production
# held "FC Thun / Lausanne-Sport - Total Corners" beside "- Exact Score" and
# "- First Team to Score" as three separate games.
#
# Built as segment x market-type rather than a flat phrase list so the half /
# inning / map variants are covered without enumerating every combination.
_DERIVATIVE_SEGMENT = (
    r'(?:(?:1st|2nd|3rd|4th|First|Second|Third|Fourth)\s+'
    r'(?:Half|Period|Quarter|Inning|Set)'
    r'|First\s+\d+\s+Innings'
    r'|\d+(?:st|nd|rd|th)\s+(?:Half|Period|Quarter|Inning|Set)'
    r'|Map\s+\d+)'
)
_DERIVATIVE_MARKET_TYPE = (
    r'(?:Exact\s+Score|Correct\s+Score|Halftime\s+Result|Half\s+Time\s+Result'
    r'|First\s+Team\s+to\s+Score|Both\s+Teams\s+to\s+Score|Total\s+Corners'
    r'|Total\s+Goals|Total\s+Points|Winner|Result'
    # #11649: two more prop labels, measured minting games. "Lakers vs. Pistons -
    # Exact Margin" put a live "Pistons - Exact Margin" @ "Lakers" in search on
    # 2026-11-08; 237 such basketball_other events commenced within 30 days of
    # that date. "- First Touchdown Scorer" minted 20 more until 2026-10-18.
    r'|Exact\s+Margin|First\s+Touchdown\s+Scorer'
    # #4242: the one label still minting rows after #2871 shipped. "Patriots vs.
    # Seahawks - Highest Scoring Quarter" named an away team on production
    # 2026-09-05, twice. The segment alternation above cannot reach it — the
    # period word is the TAIL of the market type here, not a leading "1st Half".
    r'|Highest\s+Scoring\s+(?:Quarter|Half|Period|Inning)'
    # #8854: a LINEUP prop, and the first market type measured with a TEAM in
    # front of it — "Croatia vs. England - Croatia Starting 11". It minted 55
    # phantom games from 2026-09-25 04:26Z, two per Nations League fixture
    # ("Croatia / England - Croatia Starting 11"), every one id-less. The team
    # slot is up to six words joined by a space or a BARE hyphen, so
    # "Bosnia-Herzegovina" is one team while the spaced " - " separator can never
    # be crossed — the earlier `[^-]` slot cleaned that name to "Wales - Bosnia".
    # No lazy quantifier and no `\s` inside brackets: this pattern also runs in
    # Postgres (`repair_2871_phantom_derivative_events.DERIV_RE`).
    r"|(?:[^ –—:-]+(?:[ -][^ –—:-]+){0,5}\s+)?Starting\s+(?:11|XI|Eleven|Line-?ups?))"
)
# NOTE: "- Game N" is deliberately NOT here. It designates a distinct real game
# in a series, so stripping it would merge Games 1-5 into one event — a
# data-destroying merge, the opposite of this fix. Guarded by
# test_series_game_number_is_NOT_stripped.
_DERIVATIVE_SUFFIX_RE = re.compile(
    rf'\s*[-–—]\s*(?:{_DERIVATIVE_SEGMENT}\s+)?{_DERIVATIVE_MARKET_TYPE}\s*$',
    re.IGNORECASE,
)

# "Game N:" prefix on playoff series markets (e.g., "Game 2: Minnesota at Dallas: Total Points")
_GAME_NUMBER_PREFIX_RE = re.compile(r'^Game\s+\d+\s*:\s*', re.IGNORECASE)

# "Completed Match:" prefix on settled Polymarket tennis markets
# (e.g., "Stuttgart Open: Completed Match: Player A vs Player B")
_COMPLETED_MATCH_PREFIX_RE = re.compile(r'^Completed\s+Match\s*:\s*', re.IGNORECASE)

# Trailing parenthetical context like "(Lightweight, Main Card)" or "(Round 5)"
# Common in Polymarket fight/UFC markets.
_TRAILING_PAREN_RE = re.compile(r'\s*\([^)]+\)\s*$')

# Championship context suffix like ": Gold Medal (M)" or ": Championship"
# These look like game props to _GAME_PROP_RE but are actually championship
# context on game-level markets (e.g., "USA vs Canada: Gold Medal (M)").
# Strip these BEFORE matchup extraction to avoid false prop detection.
_CHAMPIONSHIP_SUFFIX_RE = re.compile(
    r':\s*(?:.*?(?:gold|silver|bronze|medal|championship|title|final|winner'
    r'|trophy|crown|belt).*)$',
    re.IGNORECASE,
)


def _strip_more_markets(name: str) -> str:
    """Strip Polymarket container suffixes (' - More Markets' / ' - Player Props').

    Examples:
        "CF Estrela da Amadora vs. FC Porto - More Markets" → "CF Estrela da Amadora vs. FC Porto"
        "Athletics vs. Chicago White Sox - Player Props" → "Athletics vs. Chicago White Sox"
    """
    return _MORE_MARKETS_RE.sub("", name).strip()


def is_derivative_market_name(name: str) -> bool:
    """True when a market name ends in a dash-introduced market type (#2871).

    Such a market is a DERIVATIVE of a game — a prop or a period — not evidence
    that the game exists. It may link to a fixture we already hold, but it must
    never mint one: extract_matchup splits on " vs. ", so the market type stays
    glued to team_b and auto-create would stamp it as the away team's name.

    The suffix is deliberately NOT stripped from the parsed name. It is load
    bearing: `_MATCHUP_NON_GAME_KEYWORDS` reads "winner" out of
    "… - First 5 Innings Winner" to keep a period market from feeding a
    full-game blend (the G3 kill in test_kalshi_market_backfill_reserve).
    Cleaning the name would silently defeat that rule.

    Examples:
        "Vancouver FC vs. FC Supra Du Quebec - Exact Score" → True
        "Qarabag FK vs. Araz Nakhchivan PFK - 1st Half First Team to Score" → True
        "Mets vs. Dodgers - Game 4" → False (a distinct real game in a series)
        "CF Estrela da Amadora vs. FC Porto - More Markets" → False (the game's own container)
        "FC Thun vs. Lausanne-Sport" → False (hyphen inside a club name)
    """
    return bool(name) and _DERIVATIVE_SUFFIX_RE.search(name) is not None


# ── #2993: a bracket is not a game ───────────────────────────────────────────

# A tournament STAGE, matched against a whole team slot. A stage is the place a
# game happens, never a side that plays in it. Deliberately anchored end to end:
# "Grand Finals" is a stage, "Brooklyn Nets" is not, and a club whose name merely
# CONTAINS a stage word ("Final Boss Esports") is left alone.
_TOURNAMENT_STAGE_RE = re.compile(
    r'^(?:the\s+)?(?:'
    r'grand\s*finals?|finals?|semi[-\s]?finals?|quarter[-\s]?finals?'
    r'|upper\s+bracket(?:\s+final)?|lower\s+bracket(?:\s+final)?'
    r'|winners?\s+bracket|losers?\s+bracket'
    r'|group\s+stage|swiss\s+stage|play[-\s]?ins?|playoffs?'
    r'|round\s+of\s+\d+|qualifiers?|main\s+event'
    r')$',
    re.IGNORECASE,
)


def is_tournament_stage_name(name: str) -> bool:
    """True when a whole name is a bracket stage rather than a competitor (#2993).

    Examples:
        "Grand Finals" → True
        "Round of 16" → True
        "Paper Rex" → False
        "Final Boss Esports" → False (contains a stage word, is not one)
    """
    return bool(name) and _TOURNAMENT_STAGE_RE.match(name.strip()) is not None


def parens_are_unbalanced(name: str) -> bool:
    """True when a name's parentheses do not close — the fingerprint of a CUT.

    No production market name is unbalanced (0 of 940,044, measured 2026-09-04),
    so an unbalanced *parsed* name is never something a source sent us: it is
    always evidence that one of our own regexes split the title mid-token. The
    cut that #2993 is about is `_DASH_PROP_RE`/`_GAME_PROP_RE` stopping at the
    first ": " after the separator, which lands INSIDE a parenthetical when the
    title carries one:

        "VALORANT Masters - Masters Santiago (Playoffs: Playoffs): PRX vs. NRG Map 1"
                                              cut here ──┘

    leaving team_b = "Masters Santiago (Playoffs" — 15 events' worth in
    production. The unbalanced paren is not cosmetic; it is the proof that the
    parse discarded the part of the title where the real teams were.
    """
    depth = 0
    for char in name or "":
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return True
    return depth != 0


def bracket_refusal_reason(team_a: str, team_b: str) -> Optional[str]:
    """Why this parsed matchup cannot be minted as a game, or None if it can.

    #2993. Two refusals, both about names that a two-team game cannot have:

    1. A CUT name (unbalanced parens) — the parse lost the title's real content,
       so whatever it kept is not a team. See `parens_are_unbalanced`.
    2. A STAGE name ("Grand Finals", "Playoffs") — a Fortnite bracket's
       50-competitor field market titled "FNCS Major 2: Europe - Grand Finals:
       Winner" parsed to "FNCS Major 2: Europe" vs "Grand Finals" and minted a
       game. There is no pair of teams there to recover.

    Checked at the MINT and deliberately not inside `extract_matchup`: the parse
    also feeds linking, blend gating and dedup, and refusing there would change
    what links as well as what is created — the same reason `_clean_esports_matchup`
    post-processes the parsed result instead of cleaning the input string. What
    parses today still parses; it just stops stamping an event row.
    """
    for slot, name in (("home", team_a), ("away", team_b)):
        if parens_are_unbalanced(name):
            return f"{slot} name {name!r} was cut mid-token by the parse"
        if is_tournament_stage_name(name):
            return f"{slot} name {name!r} is a tournament stage, not a competitor"
    return None


# ── #3026: a question is not a game ──────────────────────────────────────────

# A competitor slot that itself carries a whole matchup. "Announcers" vs
# "Alabama vs Michigan College Basketball Game" is a broadcast prop whose title
# the parse split on the wrong separator, keeping the *series* name as one team
# and the *entire game description* as the other. A real club is never named
# "<A> vs <B>": 164 events in production match, all 164 fictional, zero
# legitimate rows lost (measured 2026-09-04).
_EMBEDDED_MATCHUP_RE = re.compile(r'\svs\.?\s', re.IGNORECASE)

# A question left in a team slot. "Who will win Nets" / "Bucks" and
# "What will the announcers say during Netherlands" / "Japan" are questions the
# parse beheaded at " vs "-ish punctuation; the tail is a real team, the head is
# never one. 13 + 86 events, zero legitimate rows.
_QUESTION_OPENER_RE = re.compile(r'^(?:who|what)\s', re.IGNORECASE)

# "Will" needs its own rule because it is also a first name. `^will\s` alone
# refuses the UFC fighters Will Fleury and Will Davis — real competitors in real
# rows. Requiring FOUR OR MORE whitespace-separated tokens separates the clause
# ("Will Greg Mueller Finish Top 3") from the person ("Will Fleury") and costs
# nothing: it still catches all 11 offenders and refuses none of the 3 people.
# Sizing the obvious rule against production and rejecting it is the #2993
# lesson applied again.
_WILL_CLAUSE_RE = re.compile(r'^will(?:\s+\S+){3,}', re.IGNORECASE)


def name_embeds_a_matchup(name: str) -> bool:
    """True when a single competitor name contains a whole matchup (#3026).

    Examples:
        "Alabama vs Michigan College Basketball Game" → True
        "Albany vs. Buffalo" → True
        "Paper Rex" → False
        "Vsevolod Kovalenko" → False (no whitespace either side of "vs")
    """
    return bool(name) and _EMBEDDED_MATCHUP_RE.search(name) is not None


def is_question_fragment(name: str) -> bool:
    """True when a whole competitor name is the head of a question (#3026).

    Examples:
        "Who will win Nets" → True
        "What will the announcers say during Netherlands" → True
        "Will Greg Mueller Finish Top 3" → True (four or more tokens)
        "Will Fleury" → False (a UFC fighter, two tokens)
        "Whoville Wanderers" → False ("Who" is not a whole token)
    """
    if not name:
        return False
    stripped = name.strip()
    return bool(
        _QUESTION_OPENER_RE.match(stripped) or _WILL_CLAUSE_RE.match(stripped)
    )


def question_refusal_reason(team_a: str, team_b: str) -> Optional[str]:
    """Why this parsed matchup is a question rather than a game, or None (#3026).

    Kept separate from `bracket_refusal_reason` on purpose: that predicate is
    also the scope of #2993's cleanup, which reads it to decide which production
    rows it may touch. Widening it in place would silently widen a repair that
    has already pre-registered its 17-row disposition. Both are called at the
    mint; neither is called inside `extract_matchup`, so what links today still
    links — only what gets STAMPED changes.

    274 production rows across the two shapes, 7 of them still non-terminal, and
    zero legitimate creations refused (measured 2026-09-04).
    """
    for slot, name in (("home", team_a), ("away", team_b)):
        if name_embeds_a_matchup(name):
            return f"{slot} name {name!r} contains a whole matchup, so it is not a competitor"
        if is_question_fragment(name):
            return f"{slot} name {name!r} is the head of a question, not a competitor"
    return None


def _strip_trailing_paren(name: str) -> str:
    """Strip trailing parenthetical context from market names.

    Examples:
        "Oliveira vs. Holloway (Lightweight, Main Card)" → "Oliveira vs. Holloway"
        "Fighter A vs Fighter B (Prelims)" → "Fighter A vs Fighter B"
    """
    return _TRAILING_PAREN_RE.sub("", name).strip()


def _strip_championship_suffix(name: str) -> str:
    """Strip championship context suffixes that look like game props.

    Examples:
        "USA vs Canada: Gold Medal (M)" → "USA vs Canada"
        "Team A vs Team B: Championship" → "Team A vs Team B"
        "Lakers vs Celtics: Total Points" → "Lakers vs Celtics: Total Points" (NOT stripped — not championship)
    """
    return _CHAMPIONSHIP_SUFFIX_RE.sub("", name).strip()


# Sport name prefix WITHOUT colon — Kalshi sometimes uses bare sport names
# before the matchup: "Ice Hockey USA vs Canada: Gold Medal (M)"
# (note: no colon between "Ice Hockey" and "USA")
_SPORT_NAME_PREFIX_RE = re.compile(
    r'^(?:Ice\s+Hockey|Field\s+Hockey|Basketball|Football|Hockey|Baseball|Soccer'
    r'|Tennis|Golf|Boxing|MMA|Curling|Figure\s+Skating|Alpine\s+Skiing)\s+',
    re.IGNORECASE,
)


def _strip_sport_name_prefix(name: str) -> str:
    """Strip bare sport name prefix (without colon) from market names.

    Examples:
        "Ice Hockey USA vs Canada: Gold Medal (M)" → "USA vs Canada: Gold Medal (M)"
        "Basketball Team A vs Team B" → "Team A vs Team B"
    """
    return _SPORT_NAME_PREFIX_RE.sub("", name).strip()


# Championship/award keywords that disqualify "Will X win?" markets
_NON_GAME_KEYWORDS = (
    "championship", "title", "trophy", "award", "mvp",
    "cup", "series", "super bowl", "pennant", "division",
    "conference", "playoff", "world series", "stanley cup",
    "premier league", "la liga", "champions league",
    "grand slam", "open", "masters", "medal", "gold",
)

# Futures/season-long descriptors that disqualify a "A vs B" *matchup* from being
# treated as a single game. A real bare-matchup name is exactly "Team A vs Team B";
# when the second capture greedily absorbs a trailing descriptor (e.g. the
# "Saints Season Series Winner" away name from "Panthers vs. Saints Season Series
# Winner"), that descriptor is the tell that this is a season-long futures market,
# not a game. This is deliberately a NARROWER list than _NON_GAME_KEYWORDS: tokens
# prone to real team-name collisions ("gold" → Gold Coast Titans, "open"/"masters"
# → tournaments used as prefixes, "grand slam") are excluded so we never reject a
# legitimate matchup. See gotcha: futures season-series were auto-created as bogus
# "closed" games with cross-league mascot logos.
_MATCHUP_NON_GAME_KEYWORDS = (
    "season series", "series winner", "regular season", "season sweep",
    "series", "championship", "title", "trophy", "award", "mvp",
    "super bowl", "pennant", "division", "conference", "playoff",
    "world series", "stanley cup", "premier league", "la liga",
    "champions league", "medal", "winner", "to win",
)


def _has_futures_matchup_keyword(*names: str) -> bool:
    """True if any of the given (matchup name / team name) strings contains a
    season-long / futures descriptor that disqualifies it from being a game.
    """
    for name in names:
        if not name:
            continue
        lowered = name.lower()
        if any(kw in lowered for kw in _MATCHUP_NON_GAME_KEYWORDS):
            return True
    return False


# Season-aggregate phrases that never appear in a single-GAME market (even a
# game prop like "Team A vs Team B: Total Points"). These compare two teams over
# a whole season ("Head-to-Head Win Total", "Season Win Total") and were being
# mislinked to closed single-game events via the game-prop colon form (#1220,
# sibling of the "Season Series Winner" bare-matchup class). Screened up front so
# BOTH the matchup and game-prop paths reject them, while real props survive.
_SEASON_AGGREGATE_KEYWORDS = (
    "head-to-head", "head to head", "win total", "wins total",
    "season win", "season wins", "regular season win",
    "make the playoffs", "make playoffs", "to make the playoffs",
    "season series", "season sweep",
)


def _is_season_aggregate_name(name: str) -> bool:
    """True if a market name describes a season-long, two-team aggregate (win
    total / head-to-head / playoff-berth) rather than a single game."""
    if not name:
        return False
    lowered = name.lower()
    return any(kw in lowered for kw in _SEASON_AGGREGATE_KEYWORDS)

# ── Dash matchup false positive prevention ───────────────────────────────────
# "English Premier League – 2nd Place" or "The Masters - Winner" are NOT matchups.
# These are standings/rankings/award markets that happen to use a dash separator.

# Ordinal placement: "1st Place", "2nd Place", "10th Place", etc.
_ORDINAL_PLACE_RE = re.compile(r'^\d+(?:st|nd|rd|th)\s+place\s*$', re.IGNORECASE)

# Known non-team terms that appear in dash-separated market names
_NON_TEAM_NAMES = frozenset({
    "winner", "loser", "champion", "champions", "mvp",
    "last place", "top scorer", "runner-up", "runners-up",
    "top 4", "top 6", "top 8", "top 10",
    "relegated", "promoted", "promotion", "relegation",
    "golden boot", "golden glove", "ballon d'or",
})


def _looks_like_team_name(name: str) -> bool:
    """
    Check if a name extracted from a dash matchup looks like a team name.

    Rejects ranking terms ("2nd Place"), award terms ("Winner"), and
    league names that are clearly not teams.
    """
    name_stripped = name.strip()
    if not name_stripped:
        return False
    name_lower = name_stripped.lower()
    # Check non-team terms
    if name_lower in _NON_TEAM_NAMES:
        return False
    # Check ordinal placements: "1st Place", "2nd Place", etc.
    if _ORDINAL_PLACE_RE.match(name_stripped):
        return False
    # League names used as market subjects (not as teams)
    # "English Premier League", "La Liga", "Champions League" etc.
    if any(kw in name_lower for kw in ("premier league", "champions league", "la liga",
                                        "serie a", "bundesliga", "ligue 1", "eredivisie")):
        return False
    return True


def is_game_level_market(
    market_name: str,
    category: Optional[str] = None,
    num_outcomes: int = 0,
    external_id: Optional[str] = None,
) -> bool:
    """
    Check if a futures market represents a game-level outcome
    (e.g., "Which team wins this game?") rather than a championship/award future.

    Detection uses multiple signals:
    1. Kalshi ticker pattern (most reliable): "KXNBAGAME-..." always = game
    2. Market NAME pattern matching (regex-based)
    3. Category prefix stripping for prefixed names

    Also handles category-prefixed names (e.g., "NBA: Warriors vs Celtics")
    by stripping the prefix before matching.

    Criteria:
    - Must match a matchup pattern (bare matchup, dash matchup, or "Will X beat Y?")
    - Must NOT be a game prop (those have stats like "Rebounds")
    - OR must have a Kalshi game ticker prefix
    """
    # Signal 1: Kalshi game ticker detection (most reliable)
    if external_id and is_kalshi_game_level_ticker(external_id):
        return True

    # Signal 2+3: Name pattern matching (with and without prefix/suffix stripping)
    # Uses the same normalization pipeline as extract_matchup() to ensure
    # consistent detection. Includes sport name prefix stripping (e.g.,
    # "Ice Hockey USA vs Canada") and championship suffix stripping (e.g.,
    # ": Gold Medal").
    for variant in _normalize_variants(market_name):
        if _check_game_level(variant):
            return True
    return False


def _check_game_level(name: str) -> bool:
    """Check if a (possibly prefix-stripped) market name is game-level."""
    if not name:
        return False

    # Season-long two-team aggregates ("...: Head-to-Head Win Total") match the
    # game-prop pattern but are NOT games — reject up front (#1220).
    if _is_season_aggregate_name(name):
        return False

    # Game prop format ("Team A at Team B: Points") IS game-level — it's
    # tied to a specific game. Check it as a matchup pattern, not a skip.
    if _GAME_PROP_RE.match(name):
        return True
    if _DASH_PROP_RE.match(name):
        return True

    # Check for matchup patterns (order matters: more specific first)
    if _WILL_WIN_AGAINST_RE.match(name):
        return True
    if _WILL_BEAT_RE.match(name):
        return True
    if _TO_BEAT_RE.match(name):
        return True
    m = _BARE_MATCHUP_RE.match(name)
    if m:
        # A season-long futures ("Panthers vs. Saints Season Series Winner")
        # matches this pattern because the second capture greedily absorbs the
        # trailing descriptor. Reject it so it is NOT auto-created as a game.
        if _has_futures_matchup_keyword(name, m.group(1), m.group(2)):
            return False
        return True
    m = _DASH_MATCHUP_RE.match(name)
    if m:
        # Validate both sides look like team names, not rankings/awards
        # Prevents "English Premier League – 2nd Place" false positives
        team_a = m.group(1).strip()
        team_b = m.group(2).strip()
        if _has_futures_matchup_keyword(name, team_a, team_b):
            return False
        if _looks_like_team_name(team_a) and _looks_like_team_name(team_b):
            return True
        return False  # Dash pattern matched but sides aren't team names
    if _WILL_WIN_RE.match(name):
        # "Will X win?" is only game-level if it's not a championship context
        name_lower = name.lower()
        if any(word in name_lower for word in _NON_GAME_KEYWORDS):
            return False
        return True

    return False


class MatchupInfo:
    """Parsed matchup information from a game-level market."""

    __slots__ = ("team_a", "team_b", "yes_team", "format_type")

    def __init__(self, team_a: str, team_b: str, yes_team: str, format_type: str):
        self.team_a = team_a      # First team in market name
        self.team_b = team_b      # Second team (may be empty for "Will X win?")
        self.yes_team = yes_team  # Which team "Yes" refers to
        self.format_type = format_type  # "bare_matchup", "will_beat", "will_win"


# Esports context that rides into BOTH team names (#2947). Polymarket spells a
# fixture "Counter-Strike: Fluxo W7M vs Back to Back (BO3) - PGL Masters
# Bucharest: South American Open Qualifier #1 Playoffs": the GAME TITLE is a
# prefix on team_a, and the best-of MARKER plus the TOURNAMENT are a suffix on
# team_b. _GAME_PROP_RE splits on the last colon, so both fragments survive into
# the matchup and _create_event_from_prediction_market stamps them as team
# names. Production held 366 such events.
#
# The tournament is an OPEN set — it cannot be enumerated, and cutting at the
# last dash would eat hyphenated club names and merge "- Game 4"/"- Game 5" of a
# series. So the rule anchors on the one CLOSED token in the string, the "(BOn)"
# marker, and treats everything after it as context. Measured 2026-09-04:
# 366/366 of the polluted events carry the marker, and 19,990/19,990 markets
# carrying it also carry a "<game title>: " prefix — a total signal both ways.
_ESPORTS_BEST_OF_RE = re.compile(r'\s*\(BO\s*\d+\)')
# The game title, taken structurally rather than as a list of games (Polymarket
# adds titles; a vocabulary would rot). Bounded so it can never swallow half a
# matchup: short, and no " vs " inside it.
_ESPORTS_TITLE_PREFIX_RE = re.compile(r'^(?!.*\bvs?\.?\s)[^:]{1,30}:\s+', re.IGNORECASE)
# A context segment that is really a derivative market type ("Map 2 Winner"),
# anchored whole so a tournament called "Winners Bracket" is not mistaken for
# one. Matched per dash/colon-delimited segment of the context, not as a
# substring: the cost of a false positive is a name left polluted (visible,
# harmless), and the cost of a false negative is a map prop minted as a
# clean-looking game — the fake that CERT-880 ruled against.
_ESPORTS_CONTEXT_DERIVATIVE_RE = re.compile(
    rf'^(?:{_DERIVATIVE_SEGMENT}\s+)?{_DERIVATIVE_MARKET_TYPE}$', re.IGNORECASE
)


def _esports_context_is_derivative(context: str) -> bool:
    """True when any segment of the post-marker context names a market type."""
    return any(
        _ESPORTS_CONTEXT_DERIVATIVE_RE.match(piece.strip())
        for piece in re.split(r'[-–—:]', context)
        if piece.strip()
    )


def _clean_esports_matchup(result: MatchupInfo, market_name: str) -> MatchupInfo:
    """Cut the game title and the tournament off an esports matchup (#2947).

    Applied to the PARSED matchup, deliberately not to the input string. Cleaning
    the string first would make thousands of titles that parse to None today
    ("… vs … (BO3) - IEM Beijing", with no trailing stage segment) start parsing,
    and every one of them would mint an event — 19,327 unlinked markets' worth of
    flood, which is a different decision than this one and not one taken here.
    Post-processing changes the NAMES and nothing else: what parsed before parses
    now, and what returned None still returns None.

    Examples:
        "Counter-Strike: TYLOO" / "Rare Atom (BO3) - IEM Beijing" → "TYLOO" / "Rare Atom"
        "FC Thun" / "Lausanne-Sport" → unchanged (no marker, so the rule sleeps)
    """
    if not result.team_b or not _ESPORTS_BEST_OF_RE.search(result.team_b):
        return result

    # THE LOAD-BEARING GUARD. "… (BO3) - Map 2 Winner" is a derivative under
    # #2871 and must stay refusable: cleaning it would hand auto-create a
    # game-shaped name and re-open the hole that issue closed. No production row
    # does this today (0 of 19,990) — the guard is what keeps that true.
    if is_derivative_market_name(market_name):
        return result

    head, _, context = result.team_b.partition(
        _ESPORTS_BEST_OF_RE.search(result.team_b).group(0)
    )
    if _esports_context_is_derivative(context) or _esports_context_is_derivative(
        market_name.rpartition(":")[2]
    ):
        return result

    team_b = head.strip()
    team_a = _ESPORTS_TITLE_PREFIX_RE.sub("", result.team_a).strip()
    if not team_a or not team_b:
        return result  # never trade a polluted name for an empty one

    yes_team = result.yes_team
    if yes_team == result.team_a:
        yes_team = team_a
    elif yes_team == result.team_b:
        yes_team = team_b
    return MatchupInfo(team_a, team_b, yes_team, result.format_type)


#: #9827. Market-type words #2947's segment rule does not name ("- Games Total",
#: "- Map Handicap"). A backstop only: measured on production 2026-09-30, 0 of
#: the 1,355 Gamma-`moneyline` esports titles of 14 days carry any of them after
#: the marker, so it refuses nothing real — and a derivative title that ever did
#: would still have to carry Gamma's exact `moneyline` label to reach the join.
_ESPORTS_WINNER_CONTEXT_REFUSE_RE = re.compile(
    r"\b(?:total|handicap|map|o/u|over|under|spread|kills?|first\s+blood)\b",
    re.IGNORECASE,
)


def esports_winner_matchup_name(market_name: str) -> Optional[str]:
    """``A vs B`` behind Polymarket's esports match-winner title, or None. #9827.

    Polymarket spells every esports match winner ``<Game>: A vs B (BOn) -
    <Tournament>``, and `is_game_level_market` reads none of them: the game title
    is not on `_CATEGORY_PREFIX_RE` and the tournament tail rides on team_b. The
    only ones that ever linked were titles whose TOURNAMENT held its own colon
    ("CCT Europe Closed Qualifier: Series #10"), which `_GAME_PROP_RE` then
    split — an accident, and those tournaments ended on 2026-09-27.

    **SEARCH NAME ONLY.** #2947 deliberately left these titles unable to MINT
    (a 19k-row flood). The caller uses this answer to JOIN a row that already
    exists and passes ``allow_create=False``; nothing here changes what
    `extract_matchup` or `is_game_level_market` answer for the raw title.

    Anchored on the same closed token #2947 anchors on, the ``(BOn)`` marker,
    and refused on the derivative reads of the post-marker context: any segment
    naming a market type (#2947's rule, "- Map 1 Winner"), or a market-type word
    it does not name. A derivative suffix with no marker never gets that far.
    What is left before the marker must be a bare two-sided matchup, and the
    game title must be the one short prefix.

    Examples:
        "Counter-Strike: Revenge vs Passion Academy (BO3) - United21 Group B"
            → "Revenge vs Passion Academy"
        "LoL: T1 vs Gen.G (BO5)" → "T1 vs Gen.G"
        "Counter-Strike: Revenge vs Passion Academy - Map 1 Winner" → None
        "Revenge vs Passion Academy (BO3)" → None (no game title)
    """
    if not market_name:
        return None
    marker = _ESPORTS_BEST_OF_RE.search(market_name)
    if marker is None:
        return None
    head, context = market_name[:marker.start()], market_name[marker.end():]
    if _esports_context_is_derivative(
        context
    ) or _ESPORTS_WINNER_CONTEXT_REFUSE_RE.search(context):
        return None
    # The game title is the text before the ONE colon in the head. Read by
    # position, not with `_ESPORTS_TITLE_PREFIX_RE`: that pattern runs on team_a
    # alone and refuses any string holding " vs ", which the head always does.
    title, colon, matchup = head.partition(":")
    matchup = matchup.strip()
    if (
        not colon
        or not _ESPORTS_TITLE_PREFIX_RE.match(title + ": ")
        or not matchup
        or ":" in matchup
    ):
        return None
    if not _BARE_MATCHUP_RE.match(matchup) or not _check_game_level(matchup):
        return None
    return matchup


def matchup_for_link_search(
    matchup: Optional[MatchupInfo], market_name: str
) -> Optional[MatchupInfo]:
    """A derivative's matchup with the market type off team_b — SEARCH ONLY (#6134).

    THE SECOND HALF OF `is_derivative_market_name`'s CONTRACT HAS NEVER BEEN
    REACHABLE. That docstring says such a row "may link to a fixture we already
    hold, but it must never mint one". Only the refusal was ever built. Because
    `extract_matchup` splits on " vs. ", the market type stays glued to team_b —
    `"UD Las Palmas - Exact Score"` — and every team comparison in the search
    (`_find_matching_event`'s ILIKE terms and the `_fuzzy_team_match` verify
    gate) is made against a string no event row carries. So the away side never
    verifies and the market stays unattached for good.

    Measured on production 2026-09-14 10:15Z, one fixture of many: Polymarket
    publishes `SD Eibar vs. UD Las Palmas` (market 61019304, linked to event
    15312462) beside five sibling parents for the SAME match — Exact Score,
    Halftime Result, First Team to Score, Second Half Result, Total Corners —
    each with its OWN `polymarket_event_id`, so #5821's container-sibling
    channel (which keys on a SHARED provider event id) cannot reach them either.
    All five sit at `event_id IS NULL`.

    APPLIED TO THE SEARCH COPY, NEVER TO THE ONE AUTO-CREATE SEES. The caller
    keeps the original matchup for `_create_event_from_prediction_market`, where
    the suffix is still load-bearing: #2871 exists because that function stamps
    `matchup.team_b` as the away team's name, and one fixture minted one phantom
    event per prop type. That path is also gated on the RAW name, so this helper
    cannot re-open it from either direction.

    The parsed NAME is untouched, which is what keeps the other two guards
    intact — `is_game_level_market` still reads "winner" out of
    "- First 5 Innings Winner" (the G3 kill, pinned by
    `test_the_suffix_is_left_on_the_parsed_name`), and `_class_says_game_winner`
    still refuses every one of these rows as a blend speaker, so attaching them
    cannot put an Exact Score price in the hero (#5031).

    Examples:
        "SD Eibar vs. UD Las Palmas - Exact Score"  → team_b "UD Las Palmas"
        "FC Thun vs. Lausanne-Sport"                → unchanged (not a derivative)
        "Mets vs. Dodgers - Game 4"                 → unchanged (a distinct real game)
    """
    if matchup is None or not matchup.team_b:
        return matchup
    if not is_derivative_market_name(market_name):
        return matchup

    team_b = _DERIVATIVE_SUFFIX_RE.sub("", matchup.team_b).strip()
    if not team_b or team_b == matchup.team_b:
        return matchup  # never trade a real name for an empty one

    yes_team = matchup.yes_team
    if yes_team == matchup.team_b:
        yes_team = team_b
    return MatchupInfo(matchup.team_a, team_b, yes_team, matchup.format_type)


def extract_matchup(market_name: str, external_id: Optional[str] = None) -> Optional[MatchupInfo]:
    """
    Extract team names and determine "Yes" team from a game-level market name.

    Returns MatchupInfo or None if not a recognized format.
    Handles category-prefixed names (e.g., "NBA: Warriors vs Celtics").

    Conventions:
    - "Team A at Team B" → Yes = Team A (first listed team in "at" format)
    - "Team A vs Team B" → Yes = Team A (first listed team)
    - "Team A v Team B" → Yes = Team A (first listed team)
    - "Team A - Team B" → Yes = Team A (first listed team)
    - "Will Team A beat Team B?" → Yes = Team A
    - "Will Team A win against Team B?" → Yes = Team A
    - "Will Team A win?" → Yes = Team A (team_b will be empty)
    """
    # Try progressively more aggressive normalization:
    # 1. Raw name
    # 2. Prefix stripped
    # 3. Parenthetical stripped
    # 4. Both stripped
    for name in _normalize_variants(market_name):
        result = _extract_matchup_impl(name)
        if result:
            return _clean_esports_matchup(result, market_name)
    return None


def _normalize_variants(market_name: str) -> list:
    """Generate progressively normalized variants of a market name.

    Applies progressively more aggressive normalization:
    1. Raw name
    2. Category prefix stripped ("NBA: ..." → "...")
    3. Sport name prefix stripped ("Ice Hockey ..." → "...")
    4. Trailing parenthetical stripped ("... (M)" → "...")
    5. Championship suffix stripped (": Gold Medal" → "")
    6. All combinations of the above

    Example: "Ice Hockey USA vs Canada: Gold Medal (M)"
      → strip sport name: "USA vs Canada: Gold Medal (M)"
      → strip championship: "USA vs Canada"
      → matches _BARE_MATCHUP_RE!
    """
    # Strip suffixes/prefixes that pollute team names
    base = _strip_more_markets(market_name)
    base = _GAME_NUMBER_PREFIX_RE.sub("", base).strip() or base
    # Start with the cleaner base if different, then fall back to raw
    variants = [base] if base != market_name else [market_name]
    stripped_prefix = _strip_category_prefix(base)
    # After stripping the tournament prefix, strip "Completed Match:" sub-prefix
    # (e.g., "Stuttgart Open: Completed Match: Player A vs Player B"
    #  → "Completed Match: Player A vs Player B" → "Player A vs Player B")
    stripped_prefix_completed = _COMPLETED_MATCH_PREFIX_RE.sub("", stripped_prefix).strip()
    stripped_sport = _strip_sport_name_prefix(base)
    stripped_paren = _strip_trailing_paren(base)
    stripped_champ = _strip_championship_suffix(base)
    stripped_sport_champ = _strip_championship_suffix(stripped_sport)
    stripped_sport_paren = _strip_trailing_paren(stripped_sport)
    stripped_sport_both = _strip_championship_suffix(_strip_trailing_paren(stripped_sport))
    stripped_prefix_champ = _strip_championship_suffix(stripped_prefix)
    stripped_all = _strip_championship_suffix(_strip_trailing_paren(stripped_prefix))
    for v in (
        base,  # " - More Markets" stripped
        stripped_sport_both, stripped_sport_champ, stripped_sport_paren,
        stripped_sport, stripped_all, stripped_prefix_champ,
        stripped_prefix_completed, stripped_prefix, stripped_paren, stripped_champ,
    ):
        if v and v != market_name and v not in variants:
            variants.append(v)
    return variants


def _extract_matchup_impl(market_name: str) -> Optional[MatchupInfo]:
    """Core matchup extraction logic."""
    if not market_name:
        return None

    # Season-long two-team aggregates are not games (#1220) — do not extract a
    # matchup, so they are never auto-linked/created as game events.
    if _is_season_aggregate_name(market_name):
        return None

    # Game prop format: "Team A at/vs Team B: Stat Type"
    # Extract the matchup — these ARE game-level markets that need event linking.
    # The stat suffix (": Points", ": Spread", etc.) is irrelevant for matching.
    m = _GAME_PROP_RE.match(market_name)
    if m:
        team_a, team_b = _restore_name_final_initial_v(market_name, m)
        return MatchupInfo(team_a, team_b, yes_team=team_a, format_type="game_prop")
    m = _DASH_PROP_RE.match(market_name)
    if m:
        team_a = m.group(1).strip()
        team_b = m.group(2).strip()
        return MatchupInfo(team_a, team_b, yes_team=team_a, format_type="game_prop")

    # "Will Team A win against/over Team B?" (check before will_win)
    m = _WILL_WIN_AGAINST_RE.match(market_name)
    if m:
        team_a = m.group(1).strip()
        team_b = m.group(2).strip()
        return MatchupInfo(team_a, team_b, yes_team=team_a, format_type="will_beat")

    # "Will Team A beat Team B?"
    m = _WILL_BEAT_RE.match(market_name)
    if m:
        team_a = m.group(1).strip()
        team_b = m.group(2).strip()
        return MatchupInfo(team_a, team_b, yes_team=team_a, format_type="will_beat")

    # "Team A to beat Team B"
    m = _TO_BEAT_RE.match(market_name)
    if m:
        team_a = m.group(1).strip()
        team_b = m.group(2).strip()
        return MatchupInfo(team_a, team_b, yes_team=team_a, format_type="to_beat")

    # "Team A at/vs/v Team B" (bare matchup)
    m = _BARE_MATCHUP_RE.match(market_name)
    if m:
        team_a, team_b = _restore_name_final_initial_v(market_name, m)
        # A season-long futures ("Panthers vs. Saints Season Series Winner")
        # matches here because team_b absorbs the trailing descriptor. Do not
        # treat it as a game matchup (prevents bogus event auto-creation).
        if _has_futures_matchup_keyword(market_name, team_a, team_b):
            return None
        return MatchupInfo(team_a, team_b, yes_team=team_a, format_type="bare_matchup")

    # "Team A - Team B" (dash matchup)
    m = _DASH_MATCHUP_RE.match(market_name)
    if m:
        team_a = m.group(1).strip()
        team_b = m.group(2).strip()
        if _has_futures_matchup_keyword(market_name, team_a, team_b):
            return None
        # Validate both sides are team names (not rankings like "2nd Place")
        if _looks_like_team_name(team_a) and _looks_like_team_name(team_b):
            return MatchupInfo(team_a, team_b, yes_team=team_a, format_type="dash_matchup")

    # "Will Team A win?"
    m = _WILL_WIN_RE.match(market_name)
    if m:
        team_a = m.group(1).strip()
        # Check it's not a championship context
        name_lower = market_name.lower()
        if any(word in name_lower for word in _NON_GAME_KEYWORDS):
            return None
        return MatchupInfo(team_a, "", yes_team=team_a, format_type="will_win")

    return None


# Shortest name allowed to bind as a whole-word acronym in _fuzzy_team_match.
# Three, because that is the shortest real acronym in the corpus (TCU, USC, UAB,
# UCF, LIU, SMU, BYU, VMI, LSU, PSG, QPR) and because it keeps every two-letter
# club designator ("fc", "sc", "ac", "as", "cf", "us") below the floor, where it
# cannot bind two different clubs to each other. It is NOT sufficient on its own
# — _MATCH_STOPWORDS also holds three-letter entries — so the check below refuses
# that set by name as well.
_ACRONYM_MIN_LEN = 3


def _writes_token_as_an_acronym(token: str, source: str) -> bool:
    """True when ``source`` writes ``token`` in capitals among lowercase words.

    Length alone cannot tell an acronym from a surname: "TCU" and "Gea" are the
    same shape once normalized — three lowercase characters — so the whole-word
    test below reads "gea" as a token of "arthur gea" exactly as it reads "tcu"
    as a token of "tcu horned frogs". It did, and it bound a US Open market to
    the wrong one of two rows for the same match (golden pair 59720702).

    Case is the signal the sources actually carry: they write an acronym in
    capitals ("TCU Horned Frogs", "AIK Stockholm") and a surname in title case
    ("Arthur Gea"). This reads that, against the RAW string, before
    normalization folds it away.

    The all-caps refusal is the other half and is not decoration. A source that
    shouts every name ("ARTHUR GEA") would make every word look like an
    acronym; capitalization only carries information where the rest of the name
    is not capitalized. So a source with no lowercase letter at all is refused —
    the rule fails closed, costing a link, never inventing one.
    """
    if not any(ch.islower() for ch in source):
        return False
    for word in source.split():
        # Compare identity through the same normalizer the caller used, so the
        # two can never drift; judge case on the raw word, which still has it.
        if _normalize_name(word) != token:
            continue
        letters = [ch for ch in word if ch.isalpha()]
        if letters and all(ch.isupper() for ch in letters):
            return True
    return False


def _build_club_synonym_pairs() -> frozenset[tuple[str, str]]:
    """``AUTHORITY_SYNONYMS`` as normalized, BIDIRECTIONAL full-name pairs.

    Three properties, each load-bearing:

    * **Exact and whole-name.** A pair enters as the two complete names, both
      run through this module's own normalizer, and is consulted by equality
      only. Nothing here lets a sub-token stand for a name, which is the
      property that keeps a lookup from behaving like a rule.
    * **Bidirectional.** The source table is directional because it answers "what
      does the AUTHORITY call this" — an asymmetric question. Ours is symmetric:
      a market name and an event name meet here in either order, and which side
      holds which spelling is an accident of the ticker.
    * **The sport key is dropped, and that is the one thing given up.**
      :func:`_fuzzy_team_match` takes two strings and no sport, and threading one
      through every call site is a wider change than #3813. Sound because each
      pair is two COMPLETE club names: for the key to matter, some other sport
      would need a team literally named "Athletic Bilbao" meaning something else.

    The proof that it fuses nothing is
    ``tests/test_club_synonym_pairs_cannot_fuse_6215.py``, which asserts the
    derivation's own invariants — no normalized name has two different partners,
    the relation is symmetric, and nothing shorter than a whole name is ever a
    key. This docstring used to cite lane1b's 709-pair golden replay for that,
    and lane1b/255 was right to refuse the credit: **a frozen corpus is a
    ratchet, not a guard.** It says nothing about the thirteenth entry someone
    adds to ``AUTHORITY_SYNONYMS`` tomorrow, which is exactly when this would
    break. The replay remains real corroboration on today's table (709 pairs,
    666 passing) and is no longer asked to be more.
    """
    from app.utils.authority_name_forms import AUTHORITY_SYNONYMS

    pairs: set[tuple[str, str]] = set()
    for (_sport, ours), theirs in AUTHORITY_SYNONYMS.items():
        a = _normalize_for_matching(ours)
        b = _normalize_for_matching(theirs)
        if a and b and a != b:
            pairs.add((a, b))
            pairs.add((b, a))
    return frozenset(pairs)


#: Built once at import. The table it reads is a module-level literal, so this
#: cannot go stale against it.
_CLUB_SYNONYM_PAIRS: frozenset[tuple[str, str]] = _build_club_synonym_pairs()


#: #8980 — a venue names a school by its STATE QUALIFIER where ESPN names it by
#: its mascot. Kalshi writes "Miami (FL) vs Clemson"; the event row is "Miami
#: Hurricanes". No structural rule may bridge that: dropping the qualifier makes
#: "Miami (OH)" reach the Hurricanes just as well, and the RedHawks are a
#: different school. ESPN itself keeps the qualifier on the RedHawks ("Miami
#: (OH) RedHawks") and drops it on the Hurricanes, so only the Florida form ever
#: needs bridging. Exact, whole-name, bidirectional — the same shape as
#: ``_CLUB_SYNONYM_PAIRS`` — and kept out of ``AUTHORITY_SYNONYMS`` on purpose:
#: that table is ESPN's naming and feeds the rail; this is a venue's.
_STATE_QUALIFIED_SCHOOL_NAMES: dict[str, str] = {
    "Miami (FL)": "Miami Hurricanes",
    # #2318: three more schools a venue names one way and our row another, each on
    # a real refused pair ("The Citadel vs Charlotte", "Houston Christian vs Rice",
    # "Louisiana-Monroe vs Mississippi St."). Houston Christian is Houston Baptist
    # renamed.
    "The Citadel": "Citadel Bulldogs",
    "Houston Christian": "Houston Baptist Huskies",
    "Louisiana-Monroe": "UL Monroe Warhawks",
}


def _build_state_qualified_pairs() -> frozenset[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for venue, espn in _STATE_QUALIFIED_SCHOOL_NAMES.items():
        a = _normalize_for_matching(venue)
        b = _normalize_for_matching(espn)
        if a and b and a != b:
            pairs.add((a, b))
            pairs.add((b, a))
    return frozenset(pairs)


_STATE_QUALIFIED_PAIRS: frozenset[tuple[str, str]] = _build_state_qualified_pairs()


def _build_venue_spelling_pairs() -> frozenset[tuple[str, str]]:
    """#8100 / #13238 — a venue's whole-name spelling of a club, the same shape again.

    ``app.utils.venue_club_spellings`` holds both ``VENUE_CLUB_SPELLINGS`` and
    ``LEAGUE_CLUB_SPELLINGS`` because the twin fold and league placement read
    them too, and the consumers must not drift apart.
    """
    from app.utils.venue_club_spellings import (
        LEAGUE_CLUB_SPELLINGS,
        VENUE_CLUB_SPELLINGS,
    )

    pairs: set[tuple[str, str]] = set()
    all_items: list[tuple[str, str]] = list(VENUE_CLUB_SPELLINGS.items())
    for league_map in LEAGUE_CLUB_SPELLINGS.values():
        all_items.extend(league_map.items())
    for venue, ours in all_items:
        a = _normalize_for_matching(venue)
        b = _normalize_for_matching(ours)
        if a and b and a != b:
            pairs.add((a, b))
            pairs.add((b, a))
    # #15983: two listed spellings of one club are that club to each other as well.
    # "Cal State Bakersfield" and "CSU Bakersfield" are both our "Bakersfield".
    for venue, ours in VENUE_CLUB_SPELLINGS.items():
        for other, same in VENUE_CLUB_SPELLINGS.items():
            if ours == same and venue != other:
                pairs.add((_normalize_for_matching(venue), _normalize_for_matching(other)))
    return frozenset(pairs)


_VENUE_SPELLING_PAIRS: frozenset[tuple[str, str]] = _build_venue_spelling_pairs()


def _fuzzy_team_match(market_team: str, event_team: str) -> bool:
    """
    Check if a team name from a prediction market matches an event team name.

    Handles common variations:
    - Full name match: "Boston Celtics" == "Boston Celtics"
    - Substring: "Celtics" in "Boston Celtics"
    - Normalized (accents, case): "lakers" == "Lakers"
    - College "St." abbreviation: "Ball St." == "Ball State Cardinals"
    - Whole-word acronym: "TCU" == "TCU Horned Frogs" (but "LA" still does NOT
      reach "Los Angeles Lakers" — see the acronym block below)

    The "St." expansion is trailing-only, so "Ohio St." still does NOT match
    "Ohio Bobcats" and "St. Louis" is never read as a state school.
    """
    mt = _normalize_for_matching(market_team)
    et = _normalize_for_matching(event_team)

    if not mt or not et:
        return False

    # Exact match
    if mt == et:
        return True

    # One club, two names, both of them ours (#3813). Everything below this line
    # is a STRUCTURAL rule — containment, word-subset, acronym — and no
    # structural rule reaches "Athletic Club" from "Athletic Bilbao": they share
    # one word, and a rule that accepted that would also accept Ohio State from
    # Texas State. `authority_name_forms` makes exactly this argument at length
    # and answers it with an exact lookup; this consults THAT table rather than
    # starting a second one, so a club is named in one place and swept once.
    if (
        (mt, et) in _CLUB_SYNONYM_PAIRS
        or (mt, et) in _STATE_QUALIFIED_PAIRS
        or (mt, et) in _VENUE_SPELLING_PAIRS
    ):
        return True

    # One contains the other (for short-form vs full-form)
    # Only if the shorter string is at least 4 chars to avoid "LA" false positives
    if len(mt) >= 4 and len(et) >= 4:
        if mt in et or et in mt:
            return True

    # Word-level matching: check if all words of the shorter name appear in the longer
    mt_words = set(mt.split())
    et_words = set(et.split())
    if len(mt_words) >= 2 and len(et_words) >= 2:
        shorter = mt_words if len(mt_words) <= len(et_words) else et_words
        longer = et_words if len(mt_words) <= len(et_words) else mt_words
        if shorter.issubset(longer):
            return True

    # Acronym-as-whole-word (Q457). The >=4 containment floor above exists to stop
    # "LA" reaching "Los Angeles Lakers" — a SUBSTRING accident. But it also refuses
    # every school and club that writes itself as a three-letter acronym: Kalshi
    # ships "TCU vs North Carolina" while the event row is "TCU Horned Frogs", and
    # "tcu" is three characters, so the containment test is never even tried. Those
    # are not substring accidents — the acronym is a WHOLE WORD of the event name.
    #
    # Matching on token equality keeps the floor's intent exactly rather than
    # weakening it: "la" is not a token of "los angeles lakers", so the case the
    # floor was written for still does not match.
    #
    # The stopword refusal is not belt-and-braces. _MATCH_STOPWORDS carries the
    # names that do NOT carry identity, and it is not all two-character club
    # designators — "the" and "and" are three, and would otherwise clear the
    # floor and bind any two rows that happen to share an English article.
    # Consuming the canonical set means a stopword added later cannot silently
    # become a binding token.
    #
    # And a whole word of three characters is not yet an acronym: a tennis
    # surname is one too. The long name must WRITE it as one — capitals among
    # lowercase — or "Gea" reaches "Arthur Gea" and one match's two rows bind to
    # each other. See _writes_token_as_an_acronym.
    if len(mt) <= len(et):
        short, long_, long_raw = mt, et, event_team
    else:
        short, long_, long_raw = et, mt, market_team
    if len(short) >= _ACRONYM_MIN_LEN and short not in _MATCH_STOPWORDS:
        if short in long_.split() and _writes_token_as_an_acronym(short, long_raw):
            return True

    return False


#: A venue's over/under label, the one slash a singles market name carries.
_OVER_UNDER_RE = re.compile(r"\bO/U\b", re.IGNORECASE)


def _names_a_pair(name: Optional[str]) -> bool:
    """Is this side a doubles pair ("Balshaw/Martineau", "Balshaw / Martineau")?"""
    return isinstance(name, str) and "/" in _OVER_UNDER_RE.sub("", name)


def pair_shape(side_a: Optional[str], side_b: Optional[str]) -> Optional[bool]:
    """True: two pairs. False: two single players. None: the sides disagree. #9600."""
    a, b = _names_a_pair(side_a), _names_a_pair(side_b)
    return a if a == b else None


def pair_shapes_disagree(
    team_a: Optional[str], team_b: Optional[str],
    event_home_team: Optional[str], event_away_team: Optional[str],
) -> bool:
    """Is one side of this comparison two single players and the other two pairs? #9600.

    `_fuzzy_team_match` reads containment, so the singles market "Harris vs
    Balshaw" (Kalshi KXATPCHALLENGERMATCH-26SEP29HARBAL) named both sides of the
    doubles row "Balshaw/Martineau v Harris/Whitehouse" 15320104 and linked to
    it. The matched path then swept all eleven Polymarket legs of the singles
    match onto the doubles page ("Felix Balshaw wins Set 1 >99%"), and the
    singles match never got a row of its own.

    A doubles row writes BOTH sides as a pair, so the test needs both sides of
    each comparison to agree on a shape before it can disagree. A slash on one
    side alone is a club name, not a pair: "Bodø/Glimt v Kristiansund",
    "Scranton/Wilkes-Barre RailRiders". Those are left to the name test.
    """
    market = pair_shape(team_a, team_b)
    event = pair_shape(event_home_team, event_away_team)
    return market is not None and event is not None and market != event


def _names_both_sides(
    team_a: str, team_b: str, event_home_team: str, event_away_team: str,
) -> bool:
    """Do a two-sided market's names land on the event's two DIFFERENT sides? #9584.

    The two-sided name gate used to ask each market name "do you match home or
    away?" on its own, so two names that both match the SAME side passed it.
    Polymarket's W15 Maanshan legs are "Sun vs. Sun" (Yingqun Sun v Junlu Sun);
    both halves matched the `Sun` of `Tomic v Sun` 15320530, and six legs of a
    different match landed on Tomic's page — a ">99%" Set 1 line under its
    Additional Markets and a second fixture clock that froze the row.

    A game's two sides are never one player, so this refuses no correct link:
    one name may match both sides (the "New York" case `match_teams_to_event`
    disambiguates), as long as some assignment puts the two names on opposite
    sides.

    #9600: and a match between two players is never a match between two pairs.
    See :func:`pair_shapes_disagree`.
    """
    if pair_shapes_disagree(team_a, team_b, event_home_team, event_away_team):
        return False
    a_home = _fuzzy_team_match(team_a, event_home_team)
    a_away = _fuzzy_team_match(team_a, event_away_team)
    b_home = _fuzzy_team_match(team_b, event_home_team)
    b_away = _fuzzy_team_match(team_b, event_away_team)
    return (a_home and b_away) or (a_away and b_home)


def match_teams_to_event(
    matchup: MatchupInfo,
    event_home_team: str,
    event_away_team: str,
    external_id: str = "",
) -> Optional[dict]:
    """
    Determine how a matchup's teams map to an event's home/away teams.

    Returns a dict with:
        - "yes_is_home": True if "Yes" outcome = home team wins
        - "matched_team": which market team matched (for logging)
    Or None if teams can't be matched.
    """
    yes_team = matchup.yes_team

    # Check which event team the "Yes" team matches
    yes_matches_home = _fuzzy_team_match(yes_team, event_home_team)
    yes_matches_away = _fuzzy_team_match(yes_team, event_away_team)

    if yes_matches_home and not yes_matches_away:
        return {"yes_is_home": True, "matched_team": yes_team}
    if yes_matches_away and not yes_matches_home:
        return {"yes_is_home": False, "matched_team": yes_team}

    # If yes_team matches both (rare edge case like "New York" matching both
    # Knicks and Nets), try the other team for disambiguation
    if matchup.team_b:
        other_team = matchup.team_b
        other_matches_home = _fuzzy_team_match(other_team, event_home_team)
        other_matches_away = _fuzzy_team_match(other_team, event_away_team)

        if other_matches_home and not other_matches_away:
            # Other team is home, so yes_team is away
            return {"yes_is_home": False, "matched_team": yes_team}
        if other_matches_away and not other_matches_home:
            # Other team is away, so yes_team is home
            return {"yes_is_home": True, "matched_team": yes_team}

    # Fallback: extract team names from Kalshi ticker abbreviations.
    # Tickers like KXNBAGAME-26APR24BOSPHI encode reliable 3-letter team
    # codes that work even when the market text is generic.
    if external_id:
        ticker_teams = extract_teams_from_ticker(external_id)
        if ticker_teams:
            ticker_a, ticker_b = ticker_teams
            a_home = _fuzzy_team_match(ticker_a, event_home_team)
            a_away = _fuzzy_team_match(ticker_a, event_away_team)
            b_home = _fuzzy_team_match(ticker_b, event_home_team)
            b_away = _fuzzy_team_match(ticker_b, event_away_team)
            # ticker_a is the first team in the ticker (away in Kalshi convention)
            if a_away and b_home:
                return {"yes_is_home": b_home, "matched_team": f"ticker:{ticker_b}"}
            if a_home and b_away:
                return {"yes_is_home": True, "matched_team": f"ticker:{ticker_a}"}

    return None


def is_kalshi_tennis_match_ticker(external_id: Optional[str]) -> bool:
    """A Kalshi market that prices who wins a tennis match (not a prop about one)."""
    return isinstance(external_id, str) and external_id.strip().lower().startswith(
        _KALSHI_TENNIS_MATCH_SERIES
    )


def kalshi_contract_name_matchup(
    matchup: Optional[MatchupInfo], contract_names,
) -> Optional[MatchupInfo]:
    """The title's two players, named the way Kalshi's own contracts name them. #11022.

    Kalshi titles a tennis match with surnames and its two winner contracts with
    full names. Polymarket shortens a compound surname differently, so the two
    titles can share no name at all for one player: Kalshi
    ``KXATPCHALLENGERMATCH-26OCT13JUSHUE`` is "Justo vs Huertas Del Pino
    Cordova", its contracts are "Guido Ivan Justo" / "Arklon Huertas Del Pino
    Cordova", and Polymarket's row for the same Santa Cruz 2 match is 15329605
    "Guido Justo" / "Arklon Del Pino". The name gate refused that row on the
    title (receipt verdict ``name_mismatch``), and the market minted 15329612,
    so the reader got the match twice, one source on each page.

    This builds a second matchup from the contracts only when they are exactly
    the title's two players, one each: each contract must name its own title
    side and not the other one. Anything else (a third name, two contracts on
    one side, a contract on neither) answers ``None`` and the title stands
    alone. The matchup still goes through the unchanged ``_score_candidates``
    gate (both sides, opposite sides, pair shape, sport, window), so this adds
    the venue's own names to what is compared, never a looser comparison.
    """
    if matchup is None or not matchup.team_b:
        return None
    names = [n.strip() for n in contract_names or () if isinstance(n, str) and n.strip()]
    if len(names) != 2:
        return None
    first, second = names
    if _normalize_for_matching(first) == _normalize_for_matching(second):
        return None

    a, b = matchup.team_a, matchup.team_b
    a_first, a_second = _fuzzy_team_match(a, first), _fuzzy_team_match(a, second)
    b_first, b_second = _fuzzy_team_match(b, first), _fuzzy_team_match(b, second)
    if a_first and b_second and not a_second and not b_first:
        full_a, full_b = first, second
    elif a_second and b_first and not a_first and not b_second:
        full_a, full_b = second, first
    else:
        return None

    if matchup.yes_team == a:
        yes = full_a
    elif matchup.yes_team == b:
        yes = full_b
    else:
        return None
    return MatchupInfo(full_a, full_b, yes, matchup.format_type)


def _is_prop_or_spread_outcome(name: str) -> bool:
    """
    Check if an outcome name looks like a prop, spread, total, or O/U — NOT moneyline.

    These should be skipped in find_moneyline_outcome() to prevent fuzzy matching
    "Stanford vs Cal: O/U 148.5" as a "Stanford Cardinal" moneyline outcome.

    Catches:
    - Over/Under totals: "O/U 148.5", "Over 220.5", "Under 220.5"
    - Totals/Spreads: "Total Points", "Celtics -3.5", "+4.5"
    - Player props: "Rebounds", "Points", "Assists", "Touchdowns", "Yards", etc.
    """
    if not name:
        return False
    # Colon indicates a prop/stat suffix (e.g., "Celtics vs Warriors: O/U 229.5")
    if ":" in name:
        return True
    name_lower = name.strip().lower()
    # O/U and Over/Under patterns
    if _PROP_OUTCOME_RE.search(name_lower):
        return True
    return False


# Regex patterns that identify prop/spread/total outcomes (not moneyline)
_PROP_OUTCOME_RE = re.compile(
    r'(?:'
    # O/U patterns
    r'o/u\s*\d'
    r'|over\s+\d'
    r'|under\s+\d'
    r'|\btotal\b'
    # Spread patterns: "+4.5", "-3.5" (standalone or after team name)
    r'|[+-]\d+\.?\d*\s*$'
    # Player prop keywords
    r'|\brebounds?\b'
    r'|\bpoints?\s*(?:scored|over|under|\d)'
    r'|\bassists?\b'
    r'|\bstrikeouts?\b'
    r'|\btouchdowns?\b'
    r'|\byards?\b'
    r'|\bgoals?\s*(?:scored|over|under|\d)'
    r'|\bsacks?\b'
    r'|\binterceptions?\b'
    r'|\bthree.?pointers?\b'
    r'|\bhome\s*runs?\b'
    r'|\bhits?\s*(?:over|under|\d)'
    r'|\bblocks?\b'
    r'|\bsteals?\b'
    r'|\bshots?\s*on\s*(?:target|goal)\b'
    r'|\bcorners?\b'
    r'|\bcards?\b'
    r'|\baces?\b'
    r'|\bdouble.?faults?\b'
    r')',
    re.IGNORECASE,
)


#: The words that may legitimately survive once BOTH team names are accounted
#: for in an outcome that IS the matchup: the join, and nothing else.
#:
#: This is a list of JOINS, not a list of things to reject, and the direction is
#: the whole point. A reject-list has to enumerate every way a venue might
#: decorate a matchup — "Draw", "Empate", "Unentschieden", "Nul", a scoreline, a
#: period — in every language it publishes, and it is wrong the first time one
#: is missing. `find_three_way_partition` directly below already ruled against
#: that instrument in this file's own words ("Coherence is evidence; a spelling
#: is a guess that reads as evidence"), and three disagreeing draw vocabularies
#: already exist in this codebase. An allow-list of joins is finite, structural
#: and language-independent: anything else left over means the name asks a
#: different question from "who won", whatever that leftover happens to spell.
_MATCHUP_JOIN_TOKENS = frozenset({"vs", "v", "versus", "at"})


def outcome_name_is_the_whole_matchup(
    name: Optional[str], team_a: Optional[str], team_b: Optional[str]
) -> bool:
    """True only when the outcome name IS the matchup, not when it CONTAINS one.

    #6604. The full-matchup fallback in :func:`find_moneyline_outcome` was
    written for Polymarket's UFC shape, where the outcome name is the matchup
    itself — ``"Tai Tuivasa vs. Robelis Despaigne"``. It tested for that with
    containment, and Polymarket names a soccer draw leg
    ``"Draw (Spain vs. Portugal U20)"``, which contains both team names and no
    ``":"``. So the fallback handed back the DRAW's price as the home team's win
    probability: `/events/15312327` printed **Spain < 1 %** while Polymarket
    priced Spain at 0.9995, and `/events/15311769` printed Huddersfield at 25%,
    which was the draw.

    THE TEST IS A RESIDUE, AND THAT IS WHY IT NEEDS NO VOCABULARY. Account for
    both team names, reduce what is left to words, and discard the joins. If
    anything at all remains, the name is asking a different question from "who
    won this" — and it does not matter whether the remainder reads "Draw",
    "Empate", "3 - 1", "Regulation" or a word no one here has seen. A draw word
    list would be a guess that reads as evidence; this is decidable from the
    string.

    IT CAN ONLY EVER REFUSE MORE THAN THE TEST IT REPLACES, never accept more:
    it begins by requiring exactly the containment the old predicate required,
    and then adds a condition. So no outcome that the fallback resolves today
    can be re-pointed at a different outcome by this change — the worst it can
    do is decline, and declining is this function's documented contract
    ("Returns None — never a guess").

    The longer team name is removed first, because one can be a substring of the
    other: with ``"Portugal"`` and ``"Portugal U20"``, removing the short one
    first strands a bare ``"u20"`` in the residue and the name is refused for a
    reason that is an artefact of removal order rather than a fact about it.

    Examples::

        ("Tai Tuivasa vs. Robelis Despaigne", "Tai Tuivasa", "Robelis Despaigne")
            -> True   (residue "vs" — the join)
        ("Draw (Spain vs. Portugal U20)", "Spain", "Portugal U20")
            -> False  (residue "draw")
        ("SBV Excelsior 2 - 2 FC Utrecht", "SBV Excelsior", "FC Utrecht")
            -> False  (residue "2 2" — an exact-score leg, same class)
        ("Spain", "Spain", "Portugal U20")
            -> False  (the away team is not in the name at all)
    """
    if not name or not team_a or not team_b:
        return False

    residue = name.lower()
    # Longest first — see the docstring. Ties are irrelevant: two team names of
    # equal length cannot be substrings of one another unless they are equal,
    # and an event whose two sides carry the same name is not orientable here
    # by any rule.
    for team in sorted((team_a.lower(), team_b.lower()), key=len, reverse=True):
        if not team or team not in residue:
            # Exactly the containment the predicate this replaces required. A
            # name missing either side was already refused and still is.
            return False
        # A SPACE, not an empty string — and a mutation pass says this one is
        # safe in the direction that matters rather than load-bearing, so it is
        # recorded instead of pinned by a contrived test. Replacing with `""`
        # can fuse two adjacent residue tokens into one; two leftovers fused are
        # still a leftover, and a leftover fused with a join is still a
        # leftover, so the verdict can only ever move True -> False (refuse
        # more), never False -> True. The space is the clearer expression of
        # "this participant was here", which is why it stays.
        residue = residue.replace(team, " ", 1)

    # `[\W_]` and NOT `[^a-z0-9]`, and this is not a style preference — the
    # first draft used the ASCII form and its own guard caught it. `[^a-z0-9]`
    # deletes every non-Latin character, so `引き分け (Spain vs. Portugal U20)`
    # reduced to an EMPTY residue and was accepted as the matchup: a
    # vocabulary-free rule that silently privileges the Latin alphabet is a
    # vocabulary again, just an implicit one. `\W` is Unicode-aware in Python 3,
    # so a leftover word survives to be counted whatever script it is written
    # in; `_` is excluded separately because `\w` admits it.
    leftover = [
        token
        for token in re.sub(r"[\W_]+", " ", residue).split()
        if token not in _MATCHUP_JOIN_TOKENS
    ]
    return not leftover


def _doubles_partner_tokens(partner: str) -> frozenset[str]:
    """The words that identify one doubles partner, for :func:`_doubles_pair_match`.

    Initials carry no identity here and are dropped: our rows write
    ``Chan H-C`` / ``Gomez F`` where the venue writes ``Hao-Ching Chan`` /
    ``Federico Agustin Gomez``, and a one-letter token can never be found in a
    given name. The shared stopwords go too, so ``de`` in a surname is not the
    word that binds it. ``[^\\W_]`` is Unicode-aware, as in
    :func:`outcome_name_is_the_whole_matchup`.
    """
    return frozenset(
        token
        for token in re.findall(r"[^\W_]+", _normalize_name(partner))
        if len(token) >= 2 and token not in _MATCH_STOPWORDS
    )


def _doubles_partners(name: str) -> Optional[tuple[frozenset[str], frozenset[str]]]:
    """Two partners' identifying words, or ``None`` unless ``name`` is exactly a pair."""
    parts = name.split("/")
    if len(parts) != 2:
        return None
    partners = tuple(_doubles_partner_tokens(part) for part in parts)
    if not all(partners):
        return None
    return partners  # type: ignore[return-value]


def _doubles_pair_match(market_team: str, event_team: str) -> bool:
    """True when two doubles pairs name the same two players (#8722).

    WHY. Kalshi writes every doubles side in full — ``Casper Ruud / Alexander
    Zverev`` — and our rows carry surnames, ``Ruud / Zverev``.
    :func:`_fuzzy_team_match` normalizes ``" / "`` to ``"/"``, so the short side
    becomes the single word ``ruud/zverev``: the substring test misses and the
    word-subset test needs two words on each side. Measured 2026-09-26: 0 of 75
    doubles events carried a Kalshi reading across ATP, WTA, Challenger and
    Laver Cup, and live match 15319106 held Polymarket's 57% while Kalshi moved
    at 0.535.

    THE RULE. Both names split on ``/`` into exactly two partners. One side's
    partners must each have ALL their identifying words inside exactly ONE of the
    other side's partners, and the two must land on different partners (a
    one-to-one pairing). The check runs in both directions because either side
    may be the short one. Anything else is refused, including a surname shared by
    both partners (``Chan H-C / Chan Y-J`` against two Chans). Refusing costs one
    reading. Accepting a wrong pair would price the wrong team.

    DELIBERATELY NOT INSIDE ``_fuzzy_team_match``. The linker uses that
    function, and this rule is only for the moneyline resolvers. They already
    hold a market the linker attached to this event and only have to pick a side.
    """
    market = _doubles_partners(market_team)
    event = _doubles_partners(event_team)
    if market is None or event is None:
        return False

    def pairs_one_to_one(short: tuple, long_: tuple) -> bool:
        homes: list[int] = []
        for partner in short:
            hits = [i for i, other in enumerate(long_) if partner <= other]
            if len(hits) != 1:
                return False
            homes.append(hits[0])
        return len(set(homes)) == 2

    return pairs_one_to_one(event, market) or pairs_one_to_one(market, event)


#: Kalshi's truncated side: one or two capitals standing in for a nickname
#: (`Los Angeles C`, `Chicago WS`). Raw text, so the case is the evidence.
_CITY_INITIALS_TAIL_RE = re.compile(r"[A-Z]{1,2}")


def _city_initials_names_team(outcome_name: str, event_team: str) -> bool:
    """``Los Angeles C`` names ``LA Clippers``: city plus nickname initials. #10090.

    WHY. Kalshi writes a shared city's clubs as the city and the nickname's
    initials, and ESPN writes the Clippers as ``LA Clippers``.
    :func:`_fuzzy_team_match` cannot join those: ``los angeles c`` is not inside
    ``la clippers``, and ``normalize_name`` deletes a trailing ``c`` anyway. So
    the Clippers outcome named no side. Denver named the away side, and the
    reader priced the home team as ``1 - Denver`` and ignored the home team's
    own book. Measured 2026-10-15 04:06Z, Nuggets at Clippers (event 15326747,
    market 64805004): the home book was 0.54/0.55 and Denver's was 0.46/0.47.
    The Kalshi leg held 0.535 for 8.4 s while the home outcome stood at 0.545.

    THE RULE, the same as ``team_linking._match_league_team_by_city_initials``
    (#9617) with ESPN's city abbreviations expanded on both sides. The RAW last
    word of the outcome must be one or two capitals. Everything before it must
    equal the team's name minus a one- or two-word nickname, and the capitals
    must be that nickname's initials. ``Los Angeles C`` therefore names
    ``LA Clippers`` and does not name ``Los Angeles Lakers``. The linker's
    containment rule still lets ``Los Angeles C`` reach the Lakers, because the
    trailing ``c`` is deleted. In a Lakers-Clippers game that name therefore
    reaches both sides, and the callers refuse it (#4629). The Lakers row then
    orients the market alone. Before this arm the same name named only the
    Lakers, so with the Clippers favoured the Clippers' price was read as the
    Lakers'.

    DELIBERATELY NOT INSIDE ``_fuzzy_team_match``, for #8722's reason. The
    linker uses that function. This rule is only for the resolvers, which
    already hold a market the linker attached to this event and only have to
    pick a side.
    """
    tokens = (outcome_name or "").split()
    if len(tokens) < 2 or not _CITY_INITIALS_TAIL_RE.fullmatch(tokens[-1]):
        return False
    initials = tokens[-1]
    city = expand_city_abbreviations(_normalize_for_matching(" ".join(tokens[:-1])))
    if not city:
        return False
    words = (event_team or "").split()
    for k in (1, 2):
        if len(words) <= k:
            continue
        nickname = words[-k:]
        if "".join(word[0] for word in nickname).upper() != initials:
            continue
        team_city = expand_city_abbreviations(
            _normalize_for_matching(" ".join(words[:-k]))
        )
        if team_city == city:
            return True
    return False


def _outcome_names_team(outcome_name: str, event_team: str) -> bool:
    """The moneyline resolvers' side test: the linker's rule, plus doubles pairs
    and Kalshi's city-plus-initials sides."""
    return (
        _fuzzy_team_match(outcome_name, event_team)
        or _doubles_pair_match(outcome_name, event_team)
        or _city_initials_names_team(outcome_name, event_team)
    )


def _names_player_by_surname(outcome_name: str, event_team: str) -> bool:
    """``Eva Lys`` names ``Lys``: the stored side is the outcome's whole surname.

    Strict on purpose. The stored side, normalized, must equal the LAST whole
    word(s) of the outcome, and what precedes it must be one or two given names
    of letters only — ``Xinran Sun`` names ``Sun``; ``San Diego wins 6th inning``
    names nothing. Not :func:`tennis_twin_pairs.players_agree`: that comparator
    reads every name surname-first AND surname-last, so ``san`` from ``San Diego
    wins 6th inning`` agrees with ``San Diego Padres``, and its own docstring
    says that permissiveness is safe only behind ``classify_pair``'s guard.
    Measured over the 6,792 Kalshi/Polymarket markets linked to events in
    (-6h, +72h) on 2026-09-29, it paired 14 inning/half-winner derivative
    outcomes to a team; this rule pairs none.
    """
    # A doubles pair never passes: its "/" is not a letter. That is
    # `_doubles_pair_match`'s question, not this one.
    outcome_words = _normalize_for_matching(outcome_name).split()
    side_words = _normalize_for_matching(event_team).split()
    if not side_words or len(outcome_words) <= len(side_words):
        return False
    given = outcome_words[: -len(side_words)]
    if outcome_words[-len(side_words):] != side_words or len(given) > 2:
        return False
    return all(word.isalpha() for word in given)


def _surname_side_outcomes(
    candidates: list, event_home_team: str, event_away_team: str
) -> Optional[tuple]:
    """``(home outcome, away outcome)`` paired by surname, or ``None``. #9472.

    WHY. Kalshi stores a tennis row by surname — ``Lys v Sun`` — and prices it
    with full-name outcomes, ``Eva Lys`` / ``Xinran Sun``. :func:`_fuzzy_team_match`
    refuses a bare token of three letters or fewer on purpose (its containment
    floor, and its acronym arm's "Gea must not reach Arthur Gea"), so when BOTH
    surnames are that short neither outcome names a side and the source says
    nothing. Measured 2026-09-29 03:00Z: ``/events/15320683`` (Lys v Sun, China
    Open) carried no Kalshi leg while its linked market quoted 0.685, $11,495
    traded. ``Gao v Udvardy`` beside it spoke only because ``Udvardy`` is long.

    THE RULE. Only asked when the side test named no outcome at all.
    :func:`_names_player_by_surname` must pair the outcomes one-to-one: exactly
    one outcome names the home player and not the away one, exactly one other
    names the away player and not the home one. An outcome naming both sides, or
    a side named twice, refuses the whole reading. Refusing costs one reading;
    accepting a wrong pairing would price the wrong player.

    DELIBERATELY NOT INSIDE ``_fuzzy_team_match``, for #8722's reason: the linker
    uses that function, and this rule is only for the resolvers, which already
    hold a market the linker attached to this event and only have to pick a side.
    """
    home_hits = []
    away_hits = []
    for outcome in candidates:
        names_home = _names_player_by_surname(outcome.name, event_home_team)
        names_away = _names_player_by_surname(outcome.name, event_away_team)
        if names_home and names_away:
            return None
        if names_home:
            home_hits.append(outcome)
        elif names_away:
            away_hits.append(outcome)
    if len(home_hits) != 1 or len(away_hits) != 1:
        return None
    return home_hits[0], away_hits[0]


def find_moneyline_outcome(
    outcomes: list,
    matchup: MatchupInfo,
    event_home_team: str,
    event_away_team: str,
) -> Optional[tuple]:
    """
    Find the moneyline outcome for the "yes" team from a list of FuturesOutcome objects.

    Polymarket game events may bundle moneyline, spread, and totals as separate
    outcomes under one market. This function identifies the correct moneyline
    outcome by matching outcome names against team names.

    Returns (outcome, yes_is_home) tuple, or None if no moneyline outcome found.

    Strategy:
    1. Try to find an outcome whose name fuzzy-matches either event team
    2. Among matched outcomes, pick the one matching the yes_team
    3. Fall back to first outcome by rank if only 1-2 outcomes exist
    """
    # Build list of outcomes that match a team name
    home_outcomes = []
    away_outcomes = []
    side_candidates = []

    for outcome in outcomes:
        if not outcome.name or outcome.current_probability is None:
            continue
        prob = float(outcome.current_probability)
        if prob <= 0 or prob >= 1:
            continue

        # Skip prop/spread/total outcomes before fuzzy matching
        if _is_prop_or_spread_outcome(outcome.name):
            continue
        side_candidates.append(outcome)

        # AN OUTCOME THAT MATCHES BOTH TEAMS NAMES NEITHER SIDE (#4629).
        #
        # `_fuzzy_team_match` is a containment test, so Polymarket's
        # full-matchup outcome name — `"Tai Tuivasa vs. Robelis Despaigne"` —
        # matches the home team, the away team, and the `elif` below never
        # runs. It was landing in `home_outcomes` and returning with
        # `yes_is_home=True`, i.e. the FIRST-NAMED participant's price read as
        # the home team's. The full-matchup fallback further down is written
        # for exactly this shape and orients it from the matchup parse
        # correctly; it was simply unreachable, because this loop claimed the
        # outcome and the `if home_outcomes:` return fired first.
        #
        # MEASURED, production 2026-09-10 03:45Z, UFC 331. Polymarket publishes
        # each fight twice — an `unshaped` row with the full-matchup outcome
        # and a `container_member` row with `Yes`/`No` — under one market name.
        # The `Yes`/`No` row oriented correctly, this one inverted, and
        # `compute_source_home_probability` devigs a two-market group by
        # AVERAGING them. The mean of `p` and `1 - p` is exactly 0.5, so events
        # 15190802 (book 0.17/0.83) and 15190830 (book 0.75/0.26) both stored
        # `polymarket: 0.5` and the card printed "Coin flip · Virtually even"
        # beside its own `Opened 84/16` chip. A confident 50% out of this path
        # is the arithmetic signature of an inverted pair, never of an even
        # market.
        #
        # Skipping is the honest failure and not a lost reading: the fallback
        # below resolves the full-matchup shape, and anything it cannot resolve
        # returns None, which is this function's documented contract ("Returns
        # None — never a guess"). A name that genuinely reaches both teams —
        # two same-city clubs sharing a token — is a name this classifier
        # cannot orient either, and a coin flip derived from it would be the
        # same lie with a different cause.
        matches_home = _outcome_names_team(outcome.name, event_home_team)
        matches_away = _outcome_names_team(outcome.name, event_away_team)
        if matches_home and matches_away:
            continue
        if matches_home:
            home_outcomes.append(outcome)
        elif matches_away:
            away_outcomes.append(outcome)

    # #9472: both surnames too short for the side test (`Lys v Sun` against
    # `Eva Lys` / `Xinran Sun`). Only when it named nothing, and only on a
    # one-to-one pairing — see `_surname_side_outcomes`.
    if not home_outcomes and not away_outcomes:
        paired = _surname_side_outcomes(
            side_candidates, event_home_team, event_away_team
        )
        if paired is not None:
            home_outcomes, away_outcomes = [paired[0]], [paired[1]]

    # Determine yes_is_home from matchup
    team_mapping = match_teams_to_event(matchup, event_home_team, event_away_team)

    # #10523 — THE LEGS CAN ORIENT THE MARKET WHEN THE TITLE CANNOT. Kalshi
    # titles some doubles with full names, `N. Sriram Balaji / Evan King vs
    # Sander Arends / Luke Johnson`, against an event Polymarket named
    # `Balaji/King` @ `Arends/Johnson`. `_fuzzy_team_match` cannot match the
    # title's pair to ours, so the mapping is None, while each LEG names exactly
    # one of our sides (`_outcome_names_team` reads a pair). The writer said
    # nothing and the game's blend had no Kalshi entry: 4 of the 7 unwritten
    # Kalshi doubles over 14 days (Nov 8, read-only).
    #
    # Only when the legs name BOTH sides, one leg each: then the market's two
    # outcomes are exactly our two teams, so no orientation is borrowed from a
    # title we could not read. A market sharing one team with this event names
    # one side at most and still answers None, as before.
    if not team_mapping and not (home_outcomes and away_outcomes):
        return None

    # Sort for deterministic selection (highest probability first breaks ties stably)
    home_outcomes.sort(key=lambda o: float(o.current_probability or 0), reverse=True)
    away_outcomes.sort(key=lambda o: float(o.current_probability or 0), reverse=True)

    # Always prefer the HOME outcome — avoids oscillation when both exist.
    # When Kalshi has separate "Celtics win?" and "76ers win?" markets,
    # both home_outcomes and away_outcomes will be populated. Using home
    # consistently means we never flip between the two across poll cycles.
    if home_outcomes:
        return (home_outcomes[0], True)
    if away_outcomes:
        return (away_outcomes[0], False)

    # No leg named a side, so the gate above required the mapping: the
    # fallbacks below orient from the title, exactly as before.
    yes_is_home = team_mapping["yes_is_home"]

    # Fallback: outcome name IS the full matchup (Polymarket pattern)
    # e.g., outcome named "Pistons vs. Bulls" instead of a single team name
    #
    # ── #6604: "is the matchup" and "contains one" are different questions ────
    #
    # This used to ask for containment — both team names present, no ":" — and
    # Polymarket names its soccer draw leg `Draw (Spain vs. Portugal U20)`,
    # which satisfies that exactly. So this fallback returned the DRAW as the
    # home team's YES leg and the hero printed `P(draw)` as a win probability:
    # `/events/15312327` showed **Spain < 1 %** against a venue price of 0.9995,
    # and 44 fixtures had no second source to dilute it.
    #
    # Every guard upstream behaved as designed and that is why nothing caught
    # it: a draw is not a prop or a spread, so `_is_prop_or_spread_outcome` does
    # not claim it; #4629's `matches_home and matches_away` rule then correctly
    # refuses to give it to either side — and the empty `home_outcomes` /
    # `away_outcomes` that refusal produces is precisely the state that hands
    # control down here. The defect is this predicate's, and it is fixed here.
    #
    # `outcome_name_is_the_whole_matchup` is a strict narrowing of the old test
    # — it requires the same containment first — so this cannot re-point a
    # resolved outcome at a different one. It can only decline, which is this
    # function's documented contract ("Returns None — never a guess").
    if matchup.team_a and matchup.team_b:
        for outcome in outcomes:
            if not outcome.name or outcome.current_probability is None:
                continue
            prob = float(outcome.current_probability)
            if prob <= 0 or prob >= 1:
                continue
            # NOT props/totals/spreads, and the name must BE the matchup.
            if ":" in outcome.name:
                continue
            if outcome_name_is_the_whole_matchup(
                outcome.name, matchup.team_a, matchup.team_b
            ):
                return (outcome, yes_is_home)

    # Last resort: if 1-2 outcomes with generic names (e.g., "Yes"),
    # fall back to first valid outcome (original behavior for simple binary markets)
    _GENERIC_OUTCOME_NAMES = {"yes", "no", ""}
    if len(outcomes) <= 2:
        for outcome in outcomes:
            if (outcome.name or "").lower().strip() not in _GENERIC_OUTCOME_NAMES:
                continue  # Skip non-generic names (e.g., "Over 220.5")
            if outcome.current_probability is not None:
                prob = float(outcome.current_probability)
                if 0 < prob < 1:
                    return (outcome, yes_is_home)

    return None


#: How far a three-way market's three members may sum from 1.0 and still be read
#: as ONE partition of ONE question.
#:
#: MEASURED, not chosen: production 2026-09-15, every fully-priced three-way
#: board on an upcoming soccer fixture — 125 Kalshi (.963-1.025, median .995) and
#: 256 Polymarket (.825-1.070, median .980). **380 of those 381 sum inside this
#: band**; the one exception is a Polymarket board below .90, which is a thin or
#: stale leg and is correctly refused into the complement rather than published
#: as a partition. Kalshi quotes in whole cents and carries its spread across
#: three legs rather than two, so an exact 1.0 is never available.
#:
#: Far too tight, meanwhile, for three numbers that are not a partition: a game
#: winner beside a Both-Teams-To-Score price does not land here by accident.
#:
#: ``prematch_reading._PARTITION_TOLERANCE`` is the SERVE-side half of this and
#: is kept equal to it on purpose — a reader narrower than its writer discards
#: rows the writer published and the ship goes quietly half-inert, which is the
#: whole failure mode this issue is about. Asserted by a test, not by proximity.
_THREE_WAY_SUM_BAND = (0.90, 1.10)


def find_three_way_partition(
    outcomes: list,
    home_outcome: Any,
    event_home_team: str,
    event_away_team: str,
) -> Optional[tuple]:
    """``(away_outcome, draw_outcome)`` when this ONE market prices a three-way
    game, or ``None``.

    WHY THIS EXISTS. A soccer game winner is a THREE-WAY question and the writers
    store a home/away PAIR, so the away slot was filled with ``1 - home``. That is
    not the away side's price: it is ``P(not home)``, which hands the away team
    the opposition's price **plus the entire draw**. Measured over four days of
    completed fixtures carrying a Kalshi ``Tie`` member (#6277): the complement was
    exact on **230 of 230** snapshots, and of the 45 whose three venue prices were
    all present **21 printed the wrong favourite** — because the served favourite
    is decided by ``home > away`` and every home favourite priced under 50%, the
    ordinary case in soccer, lost that comparison to its own leftover mass. The
    photographed card (15298124) called Real Betis a 51% pre-match favourite off a
    board that priced them at 24.5%, one line above a ``Recent upset`` chip that
    was telling the truth.

    THE PARTITION IS PROVEN, NOT NAMED. The draw member is identified as "the
    outcome this market prices that is neither side and is not a prop", and the
    reading is only returned when the three prices SUM INTO ``_THREE_WAY_SUM_BAND``.
    Deliberately not a word list: there are already three separate records of the
    draw vocabulary in this codebase (``market_shape._DRAW_TOKENS``,
    ``precompute_calibration.DRAW_AUTHORITY_OUTCOME_NAMES``, and
    ``period_window_grade``'s prose), they disagree, and a fourth would be a fourth
    thing to keep in step. Coherence is evidence; a spelling is a guess that reads
    as evidence. It also carries wording this repo has never seen — a venue that
    writes ``Empate`` or ``Unentschieden`` is priced correctly by arithmetic.

    FAIL-CLOSED, AND THE CALLER'S HOME READING IS THE ANCHOR. ``home_outcome`` is
    the row :func:`find_moneyline_outcome` actually resolved, passed in rather than
    re-derived, and this returns ``None`` unless that row is itself one of the two
    competitor members found here. That is the whole orientation guard: the
    moneyline resolver has three routes that reach a number without matching the
    home team by name (the away-side fallback, the full-matchup fallback, the
    generic Yes/No last resort), and each of them already reports a home
    probability that is itself a complement. Publishing an away price beside one of
    those would pair a real number with a derived one and call the result a
    reading. Exactly one home member and exactly one away member are required for
    the same reason: two rows matching a side is Kalshi's per-team pair or an
    ambiguous name, and neither is a partition this function can orient.

    Returns the OUTCOME ROWS, never floats, so the caller stamps the same
    provenance for these members as it already does for the speaker.
    """
    if home_outcome is None:
        return None

    home_members: list = []
    away_members: list = []
    others: list = []

    for outcome in outcomes:
        if not outcome.name or outcome.current_probability is None:
            continue
        prob = float(outcome.current_probability)
        # The same 0/1 refusal `find_moneyline_outcome` applies, for the same
        # reason: a settled member prices at exactly 0 or 1 and a partition built
        # out of settled prices describes the result, not the forecast.
        if prob <= 0 or prob >= 1:
            continue
        if _is_prop_or_spread_outcome(outcome.name):
            continue

        matches_home = _outcome_names_team(outcome.name, event_home_team)
        matches_away = _outcome_names_team(outcome.name, event_away_team)
        # #4629: a name reaching BOTH teams names neither competitor. Refuse
        # the partition unless the existing draw recognizer proves that this
        # is the third member, explicitly naming this same fixture.
        if matches_home and matches_away:
            # #8814: "Draw (Bulgaria vs. Luxembourg)" names the fixture,
            # not either competitor. Reuse the anchored draw recognizer and
            # its same-fixture identity check; the full partition still needs
            # unique side members, the selected home anchor and a coherent sum.
            from app.utils.venue_settlement import _names_a_draw

            if _names_a_draw(outcome.name, event_home_team, event_away_team):
                others.append(outcome)
                continue
            return None
        if matches_home:
            home_members.append(outcome)
        elif matches_away:
            away_members.append(outcome)
        else:
            others.append(outcome)

    if len(home_members) != 1 or len(away_members) != 1 or len(others) != 1:
        return None
    if home_members[0] is not home_outcome:
        return None

    draw_outcome = others[0]
    total = (
        float(home_members[0].current_probability)
        + float(away_members[0].current_probability)
        + float(draw_outcome.current_probability)
    )
    low, high = _THREE_WAY_SUM_BAND
    if not low <= total <= high:
        return None

    return away_members[0], draw_outcome


# ── Kalshi ticker → team abbreviation extraction ──────────────────────────────
# Ticker format: KXNBAGAME-26FEB21DETCHI
#   - Sport prefix: "kxnbagame"
#   - Separator: "-"
#   - Date: "26FEB21" (YYMMMDD)
#   - Teams: "DETCHI" (concatenated abbreviations, 2-3 chars each)
#
# The date portion is always: 2-digit year + 3-letter month + 1-2 digit day
# After the date, the remaining characters are the team abbreviations.

_TICKER_DATE_RE = re.compile(
    r'^[a-z0-9]+-(\d{2}[a-z]{3}\d{1,2})(.+)$',
    re.IGNORECASE,
)

# Kalshi team abbreviation → team name fragments.
# These map ticker codes to substrings we can ILIKE match against event team names.
# Only need enough to disambiguate within a sport on a given day.
#
# NAMESPACING (#2706). A key is either BARE or suffixed with the asking sport
# (`_nfl`, `_nhl`, `_mlb`, `_mls`, `_soc`, `_wnba`). The bare keys are NOT
# sport-neutral — each one belongs to whichever sport's block it sits in, and
# `_BARE_ABBREV_OWNER` below records that. Before ownership existed the lookup
# fell back from a missing suffixed key onto ANY bare key, so every NFL city the
# NBA also occupies resolved to the NBA team: `atl_nfl` was missing, `atl` was
# `Hawks`, and Kalshi's "ATL Falcons vs PIT Steelers" was searched for as Hawks.
# 73 of 155 open `name_mismatch` receipts were that one bug. Add a bare key and
# you MUST declare its owner, or tests/test_kalshi_abbrev_sport_namespace_2706.py
# fails.
_KALSHI_TEAM_ABBREVS: dict[str, str] = {
    # NBA — owns the bare namespace (its tickers carry no sport suffix)
    "atl": "Hawks", "bos": "Celtics", "bkn": "Nets", "cha": "Hornets",
    "chi": "Bulls", "cle": "Cavaliers", "dal": "Mavericks", "den": "Nuggets",
    "det": "Pistons", "gsw": "Warriors", "hou": "Rockets", "ind": "Pacers",
    "lac": "Clippers", "lal": "Lakers", "mem": "Grizzlies", "mia": "Heat",
    "mil": "Bucks", "min": "Timberwolves", "nop": "Pelicans", "nyk": "Knicks",
    "okc": "Thunder", "orl": "Magic", "phi": "76ers", "phx": "Suns",
    "por": "Trail Blazers", "sac": "Kings", "sas": "Spurs", "tor": "Raptors",
    "uta": "Jazz", "was": "Wizards",
    # NFL — bare keys kept for tickers whose sport cannot be identified; the
    # `_nfl` namespace below is what an NFL ticker actually resolves against.
    "sf": "49ers", "kc": "Chiefs", "buf": "Bills", "bal": "Ravens",
    "gb": "Packers", "ne": "Patriots", "pit": "Steelers", "sea": "Seahawks",
    "tb": "Buccaneers", "ari": "Cardinals", "car": "Panthers",
    "cin": "Bengals", "jax": "Jaguars", "ten": "Titans",
    "lar": "Rams", "lac_nfl": "Chargers", "nyg": "Giants", "nyj": "Jets",
    "no": "Saints", "lv": "Raiders",
    # ── NFL, sport-scoped (all 32; #2706) ──
    # A PARTIAL namespace is how the collision happened — `lac_nfl` was the only
    # scoped key, so the other 31 fell back to the NBA. Keep this complete.
    "ari_nfl": "Cardinals", "atl_nfl": "Falcons", "bal_nfl": "Ravens",
    "buf_nfl": "Bills", "car_nfl": "Panthers", "chi_nfl": "Bears",
    "cin_nfl": "Bengals", "cle_nfl": "Browns", "dal_nfl": "Cowboys",
    "den_nfl": "Broncos", "det_nfl": "Lions", "gb_nfl": "Packers",
    "hou_nfl": "Texans", "ind_nfl": "Colts", "jax_nfl": "Jaguars",
    # Kalshi ships JAC, not JAX (KXNFLGAME-26SEP20JACDEN).
    "jac_nfl": "Jaguars",
    "kc_nfl": "Chiefs", "lv_nfl": "Raiders", "lar_nfl": "Rams",
    "mia_nfl": "Dolphins", "min_nfl": "Vikings", "ne_nfl": "Patriots",
    "no_nfl": "Saints", "nyg_nfl": "Giants", "nyj_nfl": "Jets",
    "phi_nfl": "Eagles", "pit_nfl": "Steelers", "sf_nfl": "49ers",
    "sea_nfl": "Seahawks", "tb_nfl": "Buccaneers", "ten_nfl": "Titans",
    "was_nfl": "Commanders",
    # NHL
    "bos_nhl": "Bruins", "nyr": "Rangers", "nyi": "Islanders",
    "njd": "Devils", "pit_nhl": "Penguins", "phi_nhl": "Flyers",
    "wsh": "Capitals", "car_nhl": "Hurricanes", "cbj": "Blue Jackets",
    "fla": "Panthers", "tbl": "Lightning", "tb_nhl": "Lightning", "tor_nhl": "Maple Leafs",
    "mtl": "Canadiens", "ott": "Senators", "buf_nhl": "Sabres",
    "det_nhl": "Red Wings", "chi_nhl": "Blackhawks", "stl": "Blues",
    "nsh": "Predators", "dal_nhl": "Stars", "min_nhl": "Wild",
    "wpg": "Jets", "col": "Avalanche", "ari_nhl": "Coyotes",
    "van": "Canucks", "cgy": "Flames", "edm": "Oilers",
    "sea_nhl": "Kraken", "vgk": "Golden Knights", "sjs": "Sharks",
    "ana": "Ducks", "lak": "Kings",
    "uta_nhl": "Mammoth", "la_nhl": "Kings",
    # MLB
    "nyy": "Yankees", "nym": "Mets", "bos_mlb": "Red Sox",
    "lad": "Dodgers", "hou_mlb": "Astros", "atl_mlb": "Braves",
    "phi_mlb": "Phillies", "tex": "Rangers", "ari_mlb": "Diamondbacks",
    "sd": "Padres", "chc": "Cubs", "chw": "White Sox", "cws": "White Sox",
    "det_mlb": "Tigers", "cle_mlb": "Guardians", "min_mlb": "Twins",
    "kc_mlb": "Royals", "stl_mlb": "Cardinals", "mil_mlb": "Brewers",
    "cin_mlb": "Reds", "pit_mlb": "Pirates", "sf_mlb": "Giants",
    "sea_mlb": "Mariners", "oak": "Athletics", "ath": "Athletics",
    "ath_mlb": "Athletics", "col_mlb": "Rockies",
    "tb_mlb": "Rays", "bal_mlb": "Orioles", "tor_mlb": "Blue Jays",
    "mia_mlb": "Marlins", "was_mlb": "Nationals", "wsh_mlb": "Nationals",
    "laa": "Angels",
    # ── Soccer — EPL (suffixed with _soc to avoid collisions) ──
    "ars_soc": "Arsenal", "avl_soc": "Aston Villa", "bou_soc": "Bournemouth",
    "bre_soc": "Brentford", "bha_soc": "Brighton", "che_soc": "Chelsea",
    "cry_soc": "Crystal Palace", "eve_soc": "Everton", "ful_soc": "Fulham",
    "ips_soc": "Ipswich", "lei_soc": "Leicester", "liv_soc": "Liverpool",
    "mci_soc": "Manchester City", "mun_soc": "Manchester United",
    "new_soc": "Newcastle", "nfo_soc": "Nottingham Forest",
    "sou_soc": "Southampton", "tot_soc": "Tottenham",
    "whu_soc": "West Ham", "wol_soc": "Wolverhampton",
    "bur_soc": "Burnley", "lut_soc": "Luton", "she_soc": "Sheffield United",
    # ── Soccer — La Liga ──
    "rma_soc": "Real Madrid", "mad_soc": "Real Madrid",
    "fcb_soc": "Barcelona", "bar_soc": "Barcelona",
    "atm_soc": "Atletico Madrid",
    "bet_soc": "Real Betis", "sev_soc": "Sevilla", "vil_soc": "Villarreal",
    "ath_soc": "Athletic Club", "rso_soc": "Real Sociedad", "val_soc": "Valencia",
    "gir_soc": "Girona", "get_soc": "Getafe", "osa_soc": "Osasuna",
    "cel_soc": "Celta Vigo", "mal_soc": "Mallorca", "ray_soc": "Rayo Vallecano",
    "ala_soc": "Alaves", "esp_soc": "Espanyol", "las_soc": "Las Palmas",
    "leg_soc": "Leganes", "vll_soc": "Valladolid",
    # ── Soccer — Bundesliga ──
    "bay_soc": "Bayern Munich", "bvb_soc": "Borussia Dortmund",
    "rbl_soc": "RB Leipzig", "lev_soc": "Bayer Leverkusen",
    "bmg_soc": "Borussia Monchengladbach", "wob_soc": "Wolfsburg",
    "svw_soc": "Werder Bremen", "scf_soc": "SC Freiburg",
    "sge_soc": "Eintracht Frankfurt", "tsg_soc": "Hoffenheim",
    "m05_soc": "Mainz", "fca_soc": "Augsburg", "fcub_soc": "Union Berlin",
    "hdh_soc": "Heidenheim", "ksh_soc": "Holstein Kiel", "vfb_soc": "Stuttgart",
    "boc_soc": "Bochum", "dsc_soc": "Arminia Bielefeld",
    # ── Soccer — Serie A ──
    "juv_soc": "Juventus", "acm_soc": "AC Milan", "int_soc": "Inter Milan",
    "nap_soc": "Napoli", "rom_soc": "Roma", "laz_soc": "Lazio",
    "fio_soc": "Fiorentina", "ata_soc": "Atalanta", "bol_soc": "Bologna",
    "tor_soc": "Torino", "udi_soc": "Udinese", "emp_soc": "Empoli",
    "sas_soc": "Sassuolo", "gen_soc": "Genoa", "mon_soc": "Monza",
    "lec_soc": "Lecce", "cag_soc": "Cagliari", "ver_soc": "Verona",
    "sal_soc": "Salernitana", "fro_soc": "Frosinone",
    # ── Soccer — Ligue 1 ──
    "psg_soc": "Paris Saint-Germain", "asm_soc": "Monaco", "olm_soc": "Marseille",
    "ol_soc": "Lyon", "lil_soc": "Lille", "ren_soc": "Rennes",
    "nic_soc": "Nice", "len_soc": "Lens", "str_soc": "Strasbourg",
    "nan_soc": "Nantes", "tou_soc": "Toulouse", "mon_soc2": "Montpellier",
    "bre_soc2": "Brest", "rei_soc": "Reims", "leh_soc": "Le Havre",
    # #11805: Kalshi names Le Havre with HAC in 26OCT30HACPSG.
    "hac_soc": "Le Havre",
    "ang_soc": "Angers", "aux_soc": "Auxerre", "steti_soc": "Saint-Etienne",
    # ── Soccer — MLS (suffixed with _mls) ──
    "atl_mls": "Atlanta United", "aus_mls": "Austin FC", "cha_mls": "Charlotte FC",
    "chi_mls": "Chicago Fire", "cin_mls": "FC Cincinnati",
    "col_mls": "Colorado Rapids", "clb_mls": "Columbus Crew",
    "dal_mls": "FC Dallas", "hou_mls": "Houston Dynamo",
    "lag_mls": "LA Galaxy", "laf_mls": "LAFC",
    "mia_mls": "Inter Miami", "min_mls": "Minnesota United",
    "mtl_mls": "CF Montreal", "nas_mls": "Nashville SC",
    "ner_mls": "New England Revolution", "nyc_mls": "New York City FC",
    "nyr_mls": "NY Red Bulls", "orl_mls": "Orlando City",
    "phi_mls": "Philadelphia Union", "por_mls": "Portland Timbers",
    "slc_mls": "Real Salt Lake", "sj_mls": "San Jose Earthquakes",
    "sea_mls": "Seattle Sounders", "stl_mls": "St. Louis City SC",
    "tor_mls": "Toronto FC", "van_mls": "Vancouver Whitecaps",
    "dc_mls": "D.C. United", "skc_mls": "Sporting Kansas City",
    "sd_mls": "San Diego FC",
    # Kalshi ships NSH (not NAS) and NE — both were being taken by the NHL
    # Predators and the NFL Patriots before the namespace was enforced (#2706).
    "nsh_mls": "Nashville SC", "ne_mls": "New England Revolution",
    # ── Soccer — Champions League (commonly used codes) ──
    "par_soc": "Paris Saint-Germain", "bay_soc2": "Bayern Munich",
    "liv_soc2": "Liverpool", "mci_soc2": "Manchester City",
    "rma_soc2": "Real Madrid", "bar_soc": "Barcelona",
    # ── WNBA (suffixed with _wnba) ──
    "con_wnba": "Connecticut Sun", "ind_wnba": "Indiana Fever",
    "lib_wnba": "New York Liberty", "lyn_wnba": "Minnesota Lynx",
    "ace_wnba": "Las Vegas Aces", "sky_wnba": "Chicago Sky",
    "sto_wnba": "Seattle Storm", "win_wnba": "Dallas Wings",
    "mer_wnba": "Phoenix Mercury", "dre_wnba": "Atlanta Dream",
    "spa_wnba": "Los Angeles Sparks", "mys_wnba": "Washington Mystics",
    "fev_wnba": "Indiana Fever", "sun_wnba": "Connecticut Sun",
    "atl_wnba": "Atlanta Dream", "chi_wnba": "Chicago Sky",
    "dal_wnba": "Dallas Wings", "hou_wnba": "Houston Comets",
    "las_wnba": "Las Vegas Aces", "lal_wnba": "Los Angeles Sparks",
    "min_wnba": "Minnesota Lynx", "nyl_wnba": "New York Liberty",
    "phx_wnba": "Phoenix Mercury", "sea_wnba": "Seattle Storm",
    "was_wnba": "Washington Mystics", "gsr_wnba": "Golden State Valkyries",
}

#: Which sport owns each UNSUFFIXED key in ``_KALSHI_TEAM_ABBREVS`` (#2706).
#:
#: A bare key is not sport-neutral — it is the entry its own block wrote. ``det``
#: is the NBA's Pistons, not "Detroit". Recording that lets a sport-scoped lookup
#: refuse a fallback that would cross into someone else's league, which is the
#: whole defect: an NFL ticker asking for ``det`` used to be handed ``Pistons``.
#:
#: The NBA's suffix is ``""`` — it is the sport that never carries one — so an
#: NBA ticker reaches its bare keys directly and is unaffected.
_BARE_ABBREV_OWNER: dict[str, str] = {
    # NBA
    **{a: "" for a in (
        "atl", "bos", "bkn", "cha", "chi", "cle", "dal", "den", "det", "gsw",
        "hou", "ind", "lac", "lal", "mem", "mia", "mil", "min", "nop", "nyk",
        "okc", "orl", "phi", "phx", "por", "sac", "sas", "tor", "uta", "was",
    )},
    # NFL
    **{a: "_nfl" for a in (
        "sf", "kc", "buf", "bal", "gb", "ne", "pit", "sea", "tb", "ari", "car",
        "cin", "jax", "ten", "lar", "nyg", "nyj", "no", "lv",
    )},
    # NHL
    **{a: "_nhl" for a in (
        "nyr", "nyi", "njd", "wsh", "cbj", "fla", "tbl", "mtl", "ott", "stl",
        "nsh", "wpg", "col", "van", "cgy", "edm", "vgk", "sjs", "ana", "lak",
    )},
    # MLB
    **{a: "_mlb" for a in (
        "nyy", "nym", "lad", "tex", "sd", "chc", "chw", "cws", "oak", "ath",
        "laa",
    )},
}


#: The one suffix every soccer competition shares — the namespace #6295 is about.
_SOC_ABBREV_SUFFIX = "_soc"


#: Which COMPETITION owns each ``_soc`` key in ``_KALSHI_TEAM_ABBREVS`` (#6295).
#:
#: `_BARE_ABBREV_OWNER` one level down. That map stops a key owned by another
#: SPORT answering your ticker; six soccer competitions share the single `_soc`
#: suffix, so the same collision reopened inside it — `lev_soc` is the
#: Bundesliga block's Bayer Leverkusen and it was answering La Liga tickers that
#: mean Levante, `par_soc` is the Champions League block's Paris Saint-Germain
#: and it was answering a Serie A ticker that means Parma.
#:
#: One flat namespace cannot hold both Levante and Bayer Leverkusen under `lev`,
#: which is why declaring the owner is the fix and a wider map is not.
#:
#: Measured on production 2026-09-16 over every open Kalshi `A vs B` market
#: (1,400 tickers, 136 soccer): three phantom events, all `kalshi`-minted with
#: no anchor of either kind — 15312871 "Bayer Leverkusen v Athletic Club" LIVE
#: on the La Liga page, 15312872 "Villarreal v Bayer Leverkusen", and 15312896
#: "Paris Saint-Germain v Genoa" on the Serie A page.
#:
#: The owner is the block the key was written in, so this map is a transcription
#: of `_KALSHI_TEAM_ABBREVS`'s own section comments, not a second opinion about
#: which league a club plays in. `tests/test_soc_league_namespace_6295.py`
#: asserts it stays one: add a `_soc` key and you MUST declare its competition.
_SOC_ABBREV_LEAGUE_OWNER: dict[str, str] = {
    # EPL
    **{a: "soccer_epl" for a in (
        "ars", "avl", "bou", "bre", "bha", "che", "cry", "eve", "ful", "ips",
        "lei", "liv", "mci", "mun", "new", "nfo", "sou", "tot", "whu", "wol",
        "bur", "lut", "she",
    )},
    # La Liga — `bar` is listed again in the Champions League block below; it is
    # Barcelona in both, and the club's own league is the honest owner.
    **{a: "soccer_spain_la_liga" for a in (
        "rma", "mad", "fcb", "bar", "atm", "bet", "sev", "vil", "ath", "rso",
        "val", "gir", "get", "osa", "cel", "mal", "ray", "ala", "esp", "las",
        "leg", "vll",
    )},
    # Bundesliga
    **{a: "soccer_germany_bundesliga" for a in (
        "bay", "bvb", "rbl", "lev", "bmg", "wob", "svw", "scf", "sge", "tsg",
        "m05", "fca", "fcub", "hdh", "ksh", "vfb", "boc", "dsc",
    )},
    # Serie A
    **{a: "soccer_italy_serie_a" for a in (
        "juv", "acm", "int", "nap", "rom", "laz", "fio", "ata", "bol", "tor",
        "udi", "emp", "sas", "gen", "mon", "lec", "cag", "ver", "sal", "fro",
    )},
    # Ligue 1
    **{a: "soccer_france_ligue_one" for a in (
        "psg", "asm", "olm", "ol", "lil", "ren", "nic", "len", "str", "nan",
        "tou", "rei", "leh", "hac", "ang", "aux", "steti",
    )},
    # Champions League — the block's own heading. `par` is the only key it adds
    # that no domestic block already holds, and it is exactly the one that was
    # answering a Serie A ticker.
    **{a: "soccer_uefa_champs_league" for a in (
        "par",
    )},
}


#: The soccer competitions `_KALSHI_TEAM_ABBREVS` actually enumerates a field for.
#:
#: Ownership can only REFUSE for these. A cup or continental ticker
#: (`soccer_uefa_champs_league`, `soccer_other`, bare `soccer`) draws its field
#: from everywhere, so every domestic key is legitimately in scope for it and a
#: refusal there would spend correct resolutions to buy nothing. That is why
#: `KXUEL…LEVCEL` ("Leverkusen vs NK Celje", where `cel` resolves La Liga's
#: Celta Vigo) is NOT fixed here — a competition whose field includes clubs we
#: hold no code for at all is a different question, recorded on #6295 rather
#: than half-answered by this map.
_SOC_LEAGUES_WITH_OWN_VOCABULARY: frozenset[str] = frozenset(
    _SOC_ABBREV_LEAGUE_OWNER.values()
) - {"soccer_uefa_champs_league"}


def _resolve_team_abbrev(
    abbrev: str,
    sport_suffix: str,
    sport_key: Optional[str] = None,
) -> Optional[str]:
    """Resolve one ticker abbreviation WITHIN the asking sport (#2706).

    The sport-scoped key wins. Failing that, the bare key is allowed only when
    no other sport owns it — an unowned bare key is shared vocabulary, but
    ``det`` belongs to the NBA and an NFL ticker may not have it.

    Returning ``None`` is the correct answer for a miss. It is strictly better
    than the wrong team: a miss falls through to the market-title parse, and for
    exactly these markets the title already carries the answer
    ("PHI Eagles vs TEN Titans"), whereas a wrong team silently searches for a
    game that does not exist and lands as ``name_mismatch``.

    ``sport_key`` is the asking ticker's COMPETITION, and it is consulted only
    inside the shared `_soc` namespace (#6295). Six soccer competitions share
    that one suffix, so the sport-scoped key winning is not enough on its own:
    `lev_soc` is the Bundesliga's Bayer Leverkusen and a La Liga ticker reading
    `LEV` means Levante. Omitting it leaves today's answer untouched, which is
    what the `sport_suffix_override` caller wants — a repay of a historical
    resolution must not be re-decided by a rule that did not exist then.
    """
    if sport_suffix == _ABBREV_NAMESPACE_UNKNOWN:
        # #3672. We hold no abbreviation vocabulary for this sport, so every
        # answer this function could give would come from another sport's. See
        # `_ABBREV_NAMESPACE_UNKNOWN`.
        return None
    if sport_suffix:
        scoped = _KALSHI_TEAM_ABBREVS.get(abbrev + sport_suffix)
        if scoped:
            if _soc_key_belongs_to_another_competition(abbrev, sport_suffix, sport_key):
                # #6295. The scoped key exists but it is another competition's
                # club. Refusing hands the market-title parse back the answer it
                # already had right ("Villarreal vs Levante") instead of minting
                # a fixture between two clubs that never meet.
                return None
            return scoped
        owner = _BARE_ABBREV_OWNER.get(abbrev)
        if owner is not None and owner != sport_suffix:
            return None
    return _KALSHI_TEAM_ABBREVS.get(abbrev)


def _soc_key_belongs_to_another_competition(
    abbrev: str,
    sport_suffix: str,
    sport_key: Optional[str],
) -> bool:
    """Is this `_soc` key owned by a competition other than the one asking? (#6295)

    Four conditions, all required, so the refusal can only ever fire on the
    collision it was written for:

    1. we are in the shared soccer namespace at all;
    2. the caller told us which competition is asking (an omitted `sport_key`
       keeps the pre-#6295 answer — see `_resolve_team_abbrev`);
    3. the asker is a league this map enumerates a field for, never a cup;
    4. the key is declared, and declared to somebody else.

    Condition 2 is DELIBERATELY REDUNDANT with condition 3 — `None` can never be
    a member of a set of sport keys, so deleting it changes no behaviour and a
    mutation pass reports it as an equivalent mutant. It is kept because it is
    the condition the `sport_suffix_override` contract actually depends on, and
    a reader who has to derive that from "None is not in the frozenset" will one
    day widen condition 3 and silently break the #3672 repair.
    """
    if sport_suffix != _SOC_ABBREV_SUFFIX or sport_key is None:
        return False
    if sport_key not in _SOC_LEAGUES_WITH_OWN_VOCABULARY:
        return False
    owner = _SOC_ABBREV_LEAGUE_OWNER.get(abbrev)
    return owner is not None and owner != sport_key


#: The namespace of a sport this module knows no abbreviations for — #3672.
#:
#: 🔴 IT IS NOT THE EMPTY STRING, AND THAT IS THE WHOLE BUG. The empty suffix
#: means "the bare namespace", which `_BARE_ABBREV_OWNER` records as belonging
#: to the NBA. `_SPORT_ABBREV_SUFFIX` was derived with `.get(sport_key, "")`, so
#: every ticker prefix whose sport key was not spelled out below — 143 of them,
#: measured, against ~30 that are actually NBA — asked the NBA's vocabulary what
#: its two- and three-letter codes meant. Kalshi's WTA Challenger ticker
#: `KXWTACHALLENGERMATCH-26SEP06DENLAC` ("Dencheva vs Lachinova") therefore
#: minted an event called **Nuggets vs Clippers**, and it rendered on
#: `/sport/tennis/wta` (live/080, #2878). 200 rows since 2026-06-01 carry NBA
#: nicknames on a non-basketball sport: 89 on `baseball_other` (`76ers vs
#: Celtics`), 39 on `americanfootball_other`, 17 across ATP and WTA, 8 on
#: esports, and one World Cup fixture called `Avalanche vs Trail Blazers`.
#:
#: The default had to flip rather than the list grow: a missing entry then reads
#: as "we do not know", which is true and harmless, instead of "ask the NBA",
#: which is false and mints a card. `_resolve_team_abbrev`'s own docstring
#: already says a miss is the better answer — "a miss falls through to the
#: market-title parse", and for exactly these markets the title carries the
#: right names ("Dencheva vs Lachinova") — so refusing costs nothing that the
#: wrong team was not already costing more of.
_ABBREV_NAMESPACE_UNKNOWN = "_unknown"

# Sport-specific abbreviation subsets. The abbreviation lookup tries the
# sport-scoped key first, then the bare one when no other sport owns it.
# Derived from KALSHI_TICKER_TO_SPORT_KEY to cover ALL game/prop ticker prefixes;
# anything not named here resolves nothing (`_ABBREV_NAMESPACE_UNKNOWN`).
_SPORT_KEY_TO_ABBREV_SUFFIX: dict[str, str] = {
    # The NBA owns the BARE namespace, and now says so out loud. It was relying
    # on the old `""` default, which is exactly what made the default unsafe to
    # change — and exactly why a namespace nobody claims in writing ends up
    # answering for 143 ticker prefixes (#3672).
    "basketball_nba": "",
    "americanfootball_nfl": "_nfl",
    # College football gets its OWN (empty) namespace rather than sharing the
    # NFL's. Sharing was harmless only while `_nfl` was empty; now that it holds
    # all 32 pro teams, an NCAAF ticker reading MIA/DET would resolve Dolphins
    # and Lions. NCAAF codes are school codes and belong to the title parse, so
    # the right answer for this map is "nothing" (#2706).
    "americanfootball_ncaaf": "_ncaaf",
    "icehockey_nhl": "_nhl",
    "baseball_mlb": "_mlb",
    "baseball_ncaa": "_mlb",
    # Soccer — all leagues share the _soc suffix
    "soccer": "_soc",
    "soccer_epl": "_soc",
    "soccer_usa_mls": "_mls",
    "soccer_spain_la_liga": "_soc",
    "soccer_germany_bundesliga": "_soc",
    "soccer_italy_serie_a": "_soc",
    "soccer_france_ligue_one": "_soc",
    "soccer_uefa_champs_league": "_soc",
    "soccer_other": "_soc",
    "soccer_olympics": "_soc",
    # WNBA
    "basketball_wnba": "_wnba",
    "basketball_wncaab": "_wnba",
}
_SPORT_ABBREV_SUFFIX: dict[str, str] = {
    prefix: _SPORT_KEY_TO_ABBREV_SUFFIX.get(sport_key, _ABBREV_NAMESPACE_UNKNOWN)
    for prefix, sport_key in _TICKER_TO_SPORT_PREFIX.items()
}


#: The `-CODE` a Kalshi OUTCOME ticker appends to its series: `KXSB-27-LAR`.
#: Anchored so it can only ever take the final segment.
#:
#: The 2-5 bound is the RANGE `_KALSHI_TEAM_ABBREVS` actually holds, not a
#: guess: `GB` at the short end, `steti_soc` (Saint-Etienne) at the long. It was
#: written `{2,4}` first — which reads right, is wrong, and silently refused the
#: one five-letter code in the map. `test_the_code_bound_covers_every_code_in_
#: the_map_6479` is what keeps the two from drifting apart again, in the
#: direction that matters: a bound SHORTER than the map is a silent
#: false-negative no reader can report, because the name simply stays truncated.
#:
#: The upper bound is a cheap pre-filter rather than a safety rule — a code the
#: map does not hold resolves to nothing whatever its length — so it is allowed
#: to be generous and is not allowed to be mean.
_OUTCOME_TEAM_CODE_RE = re.compile(r"^(?P<series>.+)-(?P<code>[A-Za-z]{2,5})$")


def extract_team_code_from_outcome_ticker(
    external_id: Optional[str],
) -> Optional[tuple[str, str]]:
    """``KXSB-27-LAR`` → ``("lar", "Rams")`` — the ONE team an outcome names.

    The single-team sibling of :func:`extract_team_codes_from_ticker`, for the
    rungs of a championship FIELD rather than the two sides of a game (#6479).

    ── WHY THE PAIR PARSER CANNOT ANSWER THIS ───────────────────────────────────

    A game ticker carries both clubs in one date-suffixed token
    (``KXNFLGAME-26SEP20GBNYJ``), and the pair parser's whole job is finding the
    split point inside it. A championship series has no date, no token and no
    second team: ``KXSB-27`` is the field and ``-LAR`` is one rung of it. The
    pair parser correctly declines — there is no pair — and every rung of the
    Super Bowl and World Series boards was therefore unresolvable.

    ── IT IS ID-ANCHORED, WHICH IS A STRONGER CLAIM THAN THE PAIR PARSER MAKES ──

    The code and the outcome are the SAME ROW: `futures_outcomes.external_id` is
    the venue's own id for the rung whose name we are reading. There is no
    correspondence to establish and nothing to disambiguate — the pair parser
    has to decide which shipped name goes with which of two codes (the
    ``Los Angeles A`` problem that `_code_matches` exists for), and here that
    question cannot arise.

    ── THE SPORT IS STILL ASKED, AND A MISS IS STILL `None` (#3672) ─────────────

    ``lar`` means the Rams in the NFL and nothing in the NBA; ``lac`` means the
    Chargers in one and the Clippers in the other. So the namespace is resolved
    from the SERIES ticker through the same two maps every other caller uses,
    and an unregistered series yields ``None`` rather than a guess. That is the
    direction #3672 settled: a miss falls through to the venue's own text, which
    is merely short, while a wrong club is a name the reader can act on.

    Pure: no database, no network, and no map of its own.
    """
    if not external_id:
        return None

    match = _OUTCOME_TEAM_CODE_RE.match(str(external_id).strip())
    if not match:
        return None
    series = match.group("series")
    code = match.group("code").lower()

    # The SERIES, deliberately, not the whole outcome ticker. They resolve the
    # same today (a prefix match cannot see the suffix), but asking the series is
    # what makes the question honest: the sport is a property of the board, and a
    # future key long enough to reach into the `-CODE` segment would otherwise
    # answer a question about the rung.
    # `get_sport_prefix_from_ticker` is this module's import alias for
    # `sport_keys.get_sport_key_from_ticker` (line 25). The alias predates this
    # function and is not renamed here.
    sport_key = get_sport_prefix_from_ticker(series)
    if not sport_key:
        return None

    suffix = _SPORT_KEY_TO_ABBREV_SUFFIX.get(sport_key, _ABBREV_NAMESPACE_UNKNOWN)
    nickname = _resolve_team_abbrev(code, suffix, sport_key)
    return (code, nickname) if nickname else None


def extract_teams_from_ticker(external_id: str) -> Optional[tuple[str, str]]:
    """
    Extract team name fragments from a Kalshi game ticker.

    Example: "KXNBAGAME-26FEB21DETCHI" → ("Pistons", "Bulls")

    Returns (team_a_name, team_b_name) tuple, or None if parsing fails.
    The names are team name fragments suitable for ILIKE matching.

    Thin wrapper over ``extract_team_codes_from_ticker`` — ONE parse, so a caller
    that needs the ticker CODES as well as the names cannot end up with a second
    implementation of the same split (#2060; ruling 021).
    """
    pair = extract_team_codes_from_ticker(external_id)
    return (pair[0][1], pair[1][1]) if pair else None


def _resolve_ticker_sport_head(head: str) -> tuple[str, Optional[str]]:
    """Resolve ``(sport_suffix, sport_key)`` for a hyphen-free ticker prefix."""
    for prefix, suffix in _SPORT_ABBREV_SUFFIX.items():
        if head.startswith(prefix):
            return suffix, _TICKER_TO_SPORT_PREFIX.get(prefix)
    return _ABBREV_NAMESPACE_UNKNOWN, None


_resolve_ticker_sport_head_cached = lru_cache(maxsize=2048)(_resolve_ticker_sport_head)


def extract_team_codes_from_ticker(
    external_id: str,
    sport_suffix_override: Optional[str] = None,
) -> Optional[tuple[tuple[str, str], tuple[str, str]]]:
    """
    Extract ``((abbrev_a, name_a), (abbrev_b, name_b))`` from a Kalshi game ticker.

    Example: "KXNBAGAME-26FEB21DETCHI" → (("det", "Pistons"), ("chi", "Bulls"))

    The CODE half matters to display callers that must decide which shipped outcome
    name is which team. Kalshi truncates `Los Angeles Angels` to `Los Angeles A`,
    and `A` is equally consistent with "Angels" and "Astros" — but the codes `laa`
    and `hou` are consistent with exactly one shipped name each. Returning only the
    nicknames threw away the disambiguator (#2060 item 3, gotcha #16).

    ``sport_suffix_override`` resolves the codes in a namespace OTHER than the one
    this ticker's prefix maps to today. There is exactly one caller — the #3672
    repair (`scripts/repair_3672_bare_namespace_event_names.py`), which must ask
    "what did this ticker resolve to BEFORE the default flipped?" to prove a stored
    name was minted by that bug rather than merely resembling it. It exists so the
    repair replays THIS function instead of reimplementing the split-point loop: a
    repair whose parser differs from the fix's either leaves rows behind or eats
    rows the fix would never have written. Passing ``""`` asks the bare namespace,
    which is what every unmapped prefix silently got before #3672.

    It is deliberately NOT plumbed through `extract_teams_from_ticker` or
    `extract_matchup_with_ticker_fallback`: the matching path must always resolve
    in the asking sport's own namespace, and an override reachable from there is a
    way to reintroduce #3672 one caller at a time.
    """
    if not external_id:
        return None

    # Strip outcome suffix (e.g., "-BOS" from "KXNBAGAME-26APR28BOSPHI-BOS")
    # Kalshi per-team markets append a team abbreviation after the event ticker.
    # The event ticker is PREFIX-DATETEAMS; the outcome adds -TEAMABBREV.
    clean_id = external_id
    parts = external_id.split("-")
    if len(parts) >= 3:
        # Check if the last part is a short team code (2-4 chars, all alpha)
        last = parts[-1]
        if 2 <= len(last) <= 4 and last.isalpha():
            clean_id = "-".join(parts[:-1])

    m = _TICKER_DATE_RE.match(clean_id)
    if not m:
        # Fallback: try original if stripping failed
        m = _TICKER_DATE_RE.match(external_id)
        if not m:
            return None

    teams_str = m.group(2).lower()
    # Strip optional time component (e.g., "1910" in KXMLBGAME-26MAR281910CWSMIL)
    # MLB tickers embed game time as 4 digits between date and team abbreviations.
    teams_str = teams_str.lstrip('0123456789')
    if len(teams_str) < 4:  # Need at least 2+2 chars for two teams
        return None

    # Determine sport suffix for disambiguation.
    #
    # #3672, second half. An UNREGISTERED prefix — one `_SPORT_ABBREV_SUFFIX` has
    # no entry for at all — used to leave this at `""`, and `""` is the NBA's bare
    # namespace, not "no namespace". So the exact bug #3672 fixed for registered
    # prefixes stayed live for unregistered ones: `KXFIBAGAME-26JUL032000CHICOL`
    # ("Chile vs Colombia") minted **Bulls vs Avalanche**, `KXSQUASHMATCH-…LAKCOL`
    # ("Lake vs Coll") minted **Kings vs Avalanche**, and `KXUFLTOTAL-…DALSTL`
    # minted **Mavericks vs Blues** — measured on production 2026-09-06, AFTER the
    # first half shipped. An unregistered prefix is precisely the "sport added
    # tomorrow" that acceptance 1 says must inherit "we do not know".
    #
    # Nothing legitimate needs the old fallthrough: all 36 prefixes that own the
    # bare namespace are `kxnba*` and every one of them is registered, so a ticker
    # reaching this default is by construction a sport we hold no vocabulary for.
    # The COMPETITION, carried beside the suffix rather than re-derived later.
    # Six soccer competitions map to the one `_soc` suffix, so the suffix alone
    # cannot say whether `lev` is this ticker's club (#6295). It stays None under
    # an override: that caller is replaying a historical resolution and must not
    # have it re-decided by a rule that postdates the row it is grading.
    sport_key: Optional[str] = None
    if sport_suffix_override is not None:
        sport_suffix = sport_suffix_override
    else:
        ext_lower = external_id.lower()
        dash_idx = ext_lower.find("-")
        if dash_idx >= 0:
            sport_suffix, sport_key = _resolve_ticker_sport_head_cached(
                ext_lower[:dash_idx]
            )
        else:
            sport_suffix, sport_key = _resolve_ticker_sport_head(ext_lower)

    # Try all possible split points (2+2, 2+3, 3+2, 3+3)
    best_pair = None
    for split_at in (2, 3):
        if split_at >= len(teams_str):
            continue
        abbrev_a = teams_str[:split_at]
        abbrev_b = teams_str[split_at:]

        if len(abbrev_b) < 2 or len(abbrev_b) > 3:
            continue

        # Look up both abbreviations inside the asking sport's namespace (#2706),
        # and inside the asking COMPETITION when that namespace is shared (#6295).
        name_a = _resolve_team_abbrev(abbrev_a, sport_suffix, sport_key)
        name_b = _resolve_team_abbrev(abbrev_b, sport_suffix, sport_key)

        if name_a and name_b:
            best_pair = ((abbrev_a, name_a), (abbrev_b, name_b))
            break  # First valid split wins

    return best_pair


# Month abbreviation → month number for ticker date parsing
_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def extract_game_date_from_ticker(external_id: str) -> Optional[datetime]:
    """
    Extract the game datetime from a Kalshi game ticker.

    Examples:
        "KXNBAGAME-26FEB21DETCHI"       → datetime(2026, 2, 21, 0, 0, tzinfo=UTC)
        "KXMLBGAME-26APR291840COLCIN"   → datetime(2026, 4, 29, 18, 40, tzinfo=UTC)

    The ticker embeds the real game date as YYMMMDD, optionally followed by
    HHMM (UTC start time). The HHMM is critical for double-headers where
    the same teams play twice on the same day.

    Returns a timezone-aware datetime, or None if parsing fails.
    """
    if not external_id:
        return None

    m = _TICKER_DATE_RE.match(external_id)
    if not m:
        return None

    date_str = m.group(1)  # e.g., "26FEB21" or "26APR29"
    rest = m.group(2)      # e.g., "DETCHI" or "1840COLCIN"

    try:
        year = 2000 + int(date_str[:2])
        month_str = date_str[2:5].lower()
        day = int(date_str[5:])
        month = _MONTH_MAP.get(month_str)
        if not month:
            return None

        # Parse optional HHMM from the start of the remaining string
        hour, minute = 0, 0
        if rest and len(rest) >= 4 and rest[:4].isdigit():
            h, mn = int(rest[:2]), int(rest[2:4])
            if 0 <= h <= 23 and 0 <= mn <= 59:
                hour, minute = h, mn

        return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
    except (ValueError, IndexError):
        return None


# The <YYMONDD>[HHMM]<TEAMS> game-id token embedded in a Kalshi game ticker.
# Unlike extract_teams_from_ticker (which needs the pro-only _KALSHI_TEAM_ABBREVS
# map), these are pure string extractions, so they work for college / esports /
# tennis tickers whose team codes are unmapped — precisely the classes that
# mislink onto a foreign event (the settled-page "foreign props" bug).
#
# 🔴 TWO THINGS MAKE THIS A KALSHI TICKER PARSER RATHER THAN A DIGIT SCANNER,
# AND #3198 IS WHAT IT COSTS TO OMIT EITHER.
#
# Before this ship the token was `\d{2}[A-Za-z]{3}\d{1,2}...`, searched
# UNANCHORED and with no month validation, so any three letters between digits
# were a month. A Polymarket condition id is 64 hex characters, hex letters are
# a-f, and `dec`/`feb`/`fac`-shaped runs turn up in them constantly: the id
# `0xd9db…ffc69a58241` yielded the "team code" `A58241`. That is not a near
# miss — it is a Kalshi answer manufactured out of a string from another venue.
#
# The cost lands in `filter_foreign_game_markets`, whose contract says
# "markets with no parseable team-code (Polymarket / non-dated) are ALWAYS
# kept". Four of the twelve Polymarket ids on the settled Wu v Alcaraz page
# parsed, so that page carried five "team codes", the filter concluded there
# were several games on it, and it deleted every market whose invented code was
# not the real Kalshi one — the match total, a sets rung, a set-games rung and
# the set-1 winner. Census over every event commencing in a 2-day window
# (2026-09-05, 1,358 events / 7,869 linked markets): **79 event pages silently
# lost 623 Polymarket markets, and all 623 were false positives** — the filter
# caught zero genuine foreign markets in the window.
#
# So the token must (a) begin at a hyphen segment boundary, which is what makes
# it a TICKER rather than a substring — Kalshi is `<SERIES>-<GAMEID>[-...]` and
# a Polymarket condition id has no hyphen at all — and (b) carry a real month
# abbreviation. This is the same discipline `_TICKER_DATE_RE` above already had,
# which is exactly why `extract_game_date_from_ticker` never fell for these ids
# and the team-code extractor did. Measured over the same 7,869 linked markets:
# 1,904 bogus non-Kalshi parses removed, **0 Kalshi tickers parse differently**.
#
# #9696: the TEAM code may begin with a DIGIT. `9Z` is 9z Globant, `1WIN`,
# `100T`, `99DREV`, `4IKI`, `1SK` (1. FC Slovácko) — Kalshi writes the club's
# own short name, and the old `[A-Za-z]` first character refused all of them,
# so `KXLOLGAME-26SEP2917009ZEST` had NO game id: its series anchored as a lone
# `market`, its map markets minted a second row an hour away, and search listed
# one match twice (`15319091` + `15319219`). Measured on production 2026-09-29
# over 21 days: ~140 Kalshi markets in 21 families carry such a code, almost
# all esports. The id is still read verbatim out of the ticker — the whole run
# from the date to the next hyphen — so the only change is that these tickers
# get one; the token still needs a letter somewhere, a hyphen boundary and a
# real month (the #3198 discipline above). `_KALSHI_GAME_TEAMS_RE` below is
# deliberately NOT widened: where the team code starts is ambiguous after a
# digit (`...0435HEIF` is HHMM+`HEIF` or a day+`35HEIF`), and its one reader
# keeps a market whose code it cannot parse.
_KALSHI_TICKER_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
_KALSHI_GAME_ID_RE = re.compile(
    rf"(?:^|-)(\d{{2}}{_KALSHI_TICKER_MONTH}\d{{1,2}}(?:\d{{4}})?"
    r"[A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*)",
    re.IGNORECASE,
)
# Same token, capturing the TEAM-code portion only (date + optional HHMM stripped).
_KALSHI_GAME_TEAMS_RE = re.compile(
    rf"(?:^|-)\d{{2}}{_KALSHI_TICKER_MONTH}\d{{1,2}}(?:\d{{4}})?([A-Za-z][A-Za-z0-9]*)",
    re.IGNORECASE,
)


def kalshi_game_id(external_id: Optional[str]) -> Optional[str]:
    """Return the uppercase <YYMONDD>[HHMM]<TEAMS> game-id of a Kalshi game
    ticker, or None when absent.

    Examples:
        "KXNCAAMBGAME-26FEB22IOWAWIS" → "26FEB22IOWAWIS"
        "KXCS2MAP-26FEB24OMEACE-1"    → "26FEB24OMEACE"
        "KXMLBGAME-26APR291840COLCIN" → "26APR291840COLCIN"
    """
    if not external_id:
        return None
    m = _KALSHI_GAME_ID_RE.search(external_id)
    return m.group(1).upper() if m else None


# Q435 — the tours whose Kalshi tickers carry a per-MATCH segment shared across
# every series that prices that match. ATP and WTA only: this is the measured
# population (production census 2026-08-29) and the one the US Open needs. ITF
# is deliberately absent — its markets are bare matchups whose ticker shape has
# not been measured here, and an unmeasured tour in this set would be a guess
# wearing an id's clothes.
_KALSHI_MATCH_SEGMENT_SPORT_KEYS = frozenset({"tennis_atp", "tennis_wta"})


def kalshi_match_segment_key(external_id: Optional[str]) -> Optional[str]:
    """The provider's OWN key for a tennis match, qualified by tour.

    Kalshi prices one tennis match through many *events*, one per series:

        KXATPMATCH-26AUG30BUBWOL          the match winner
        KXATPSETWINNER-26AUG30BUBWOL-1    set 1 winner
        KXATPEXACTMATCH-26AUG30BUBWOL     the exact score
        KXATPGTOTAL-26AUG30BUBWOL-T22     total games

    ``26AUG30BUBWOL`` is Kalshi's own event segment and it is IDENTICAL across
    all four. This function returns ``"tennis_atp:26AUG30BUBWOL"`` for every one
    of them and ``None`` for anything else.

    **Why this is not a matching heuristic.** The token is READ out of the
    provider's ticker, not inferred from a name and a time window: same source,
    same key, parsed. Two markets that return the same value are the same match
    because Kalshi says so. That is ruling 048 arm A — a shared id — and it is
    the reason this may propagate a link where ``_find_matching_event``'s name
    comparison may not.

    **What it does NOT authorize.** This keys a market to a market. It is not an
    event anchor and must never become one: Kalshi tennis stays
    ``id_kind='market'`` in ``event_provider_anchors`` under Alex's 2026-08-21
    ruling, and nothing here absorbs one event row into another.
    """
    if not external_id:
        return None
    from app.utils.sport_keys import get_sport_key_from_ticker

    sport_key = get_sport_key_from_ticker(external_id)
    if sport_key not in _KALSHI_MATCH_SEGMENT_SPORT_KEYS:
        return None
    game_id = kalshi_game_id(external_id)
    if not game_id:
        return None
    return f"{sport_key}:{game_id}"


#: #6720 — the sports beyond tennis whose Kalshi tickers carry a per-GAME
#: segment shared by every series that prices that game, measured on production
#: 2026-09-17 against the four worked specimens in the issue.
#:
#: Soccer is matched by PREFIX because Kalshi prices each league through its own
#: series family (`KXBUNDESLIGA*`, `KXLALIGA*`, `KXEPL*`, `KXSERIEA*`,
#: `KXLIGUE1*`) and `get_sport_key_from_ticker` resolves each to its own
#: `soccer_*` key; listing them one by one would silently drop the next league
#: Kalshi adds.
_KALSHI_GAME_SEGMENT_SPORT_PREFIXES = ("soccer",)
_KALSHI_GAME_SEGMENT_SPORT_KEYS = frozenset({
    "americanfootball_nfl",
    "baseball_mlb",
    "mma_mixed_martial_arts",
})


def kalshi_game_segment_key(external_id: Optional[str]) -> Optional[str]:
    """Kalshi's OWN key for one GAME, qualified by sport. #6720.

    The same idea as ``kalshi_match_segment_key`` — which this delegates to
    first, so every tennis answer is unchanged — extended to the sports where
    the identical ticker grammar was measured:

        KXBUNDESLIGASCORE-26SEP12SCFBMG   on the ESPN-anchored event
        KXBUNDESLIGATOTAL-26SEP12SCFBMG   on an id-less Kalshi auto-create
        KXBUNDESLIGASPREAD-26SEP12SCFBMG  on the same auto-create

    ``26SEP12SCFBMG`` is Kalshi's own event segment, repeated verbatim by every
    series that prices that fixture. Two markets returning the same value are
    the same game because Kalshi says so — a shared provider id on the
    candidate, which is what gotcha #32 requires before anything is drained.
    No name is compared and no time window is opened.

    **Why this is a SEPARATE function rather than a wider sport set inside
    ``kalshi_match_segment_key``.** That helper has two other consumers —
    ``is_kalshi_tennis_prop_ticker`` (may this market invent an Event?) and
    ``is_kalshi_match_segment_ticker`` (may an unlink arm second-guess this
    link?). Both encode things that are true of TENNIS and not of soccer: the
    prop test is scored against ``_KALSHI_TENNIS_MATCH_SERIES``, so every soccer
    ticker would classify as a prop and lose the right to create its own event;
    and the unlink test exists because a tennis segment's date is the DRAW date,
    whereas a soccer segment's date is the fixture's own. Widening the shared
    helper would have reached both. This one is read by the segment reconciler
    and by nothing else.

    ═══ WHY THE SCOPE IS THE SPORT PREFIX AND NOT THE SPORT KEY ═══

    The first cut of this scoped by the full ``get_sport_key_from_ticker``
    answer, and that SPLIT a third of the cup fixtures it was meant to gather.

    ``KALSHI_TICKER_TO_SPORT_KEY``'s value is not an identity — #3446 says so in
    its own words: *"the value here is not a label, it is a filter"*. For the
    five domestic leagues every leg is mapped to the competition
    (``kxlaligagame``/``spread``/``total``/``btts`` → ``soccer_spain_la_liga``),
    but for the cups and continental competitions only the ``*GAME`` leg is,
    and the other legs are mapped deliberately to the BARE PREFIX ``soccer`` —
    "some soccer competition, and I do not know which" — because a wrong precise
    key is worse than an honest broad one (CERT-2043). Scoping a GROUPING key by
    a value that is precise for one leg and coarse for the next therefore splits
    one game in two:

        KXUELGAME-26SEP16LEVCEL    -> soccer_uefa_europa_league:26SEP16LEVCEL
        KXUELBTTS-26SEP16LEVCEL    -> soccer:26SEP16LEVCEL
        KXUELSPREAD-26SEP16LEVCEL  -> soccer:26SEP16LEVCEL
        KXUELTOTAL-26SEP16LEVCEL   -> soccer:26SEP16LEVCEL

    and the reconciler then sees each half alone — ``single`` on one side,
    ``no_anchor`` on the other — and can never bring them together. Measured on
    production 2026-09-17 over the pass's whole 9,721-market read: **34 game ids
    carrying 136 markets were split this way, and 34 of 34 were the same game**
    (18 Europa League, 6 EFL Cup, 4 Copa Sudamericana, 4 Copa Libertadores,
    2 Coppa Italia). Zero were different games.

    The prefix is the honest granularity — the same call
    ``anchor_channel._sport_family`` makes, and for the same reason. It still
    refuses the thing the scope exists to refuse (an NFL and an MLB game sharing
    a date and a team code are ``americanfootball:`` and ``baseball:``), and it
    is INVARIANT under #3478, which will give those cup legs their real league
    key: on that day this key does not move, whereas the full-key scope would
    have silently re-grouped the population.

    What the prefix gives up is the competition, and that is given up HERE and
    taken back in the reconciler: :func:`kalshi_segment_competition` reports the
    competition when the map names one, and the pass refuses any segment whose
    members name two. Tennis is untouched — it returns above, still qualified by
    tour, because ``tennis_atp`` and ``tennis_wta`` are two tours and not one
    sport's two spellings.
    """
    tennis = kalshi_match_segment_key(external_id)
    if tennis:
        return tennis
    if not external_id:
        return None
    from app.utils.sport_keys import get_sport_key_from_ticker

    sport_key = get_sport_key_from_ticker(external_id)
    if not sport_key:
        return None
    if not (
        sport_key in _KALSHI_GAME_SEGMENT_SPORT_KEYS
        or sport_key.startswith(_KALSHI_GAME_SEGMENT_SPORT_PREFIXES)
    ):
        return None
    game_id = kalshi_game_id(external_id)
    if not game_id:
        return None
    return f"{sport_key.split('_', 1)[0]}:{game_id}"


def kalshi_segment_competition(external_id: Optional[str]) -> Optional[str]:
    """The COMPETITION a Kalshi ticker names, or ``None`` when it names none.

    The companion to :func:`kalshi_game_segment_key`'s prefix scope. That key
    deliberately groups ``soccer_uefa_europa_league`` with bare ``soccer``,
    because for a cup the two are the same competition described at two
    precisions. This reports the precision that was available, so the reconciler
    can refuse a segment whose members disagree:

        KXUELGAME-26SEP16LEVCEL    -> "soccer_uefa_europa_league"
        KXUELBTTS-26SEP16LEVCEL    -> None          (the map gave a prefix)
        KXLALIGAGAME-26SEP16LEVCEL -> "soccer_spain_la_liga"

    One competition plus any number of ``None``s is agreement — the ``None``s
    know nothing and contradict nothing. TWO competitions is a genuine
    collision, two different fixtures that happen to share a date and a
    six-character team code, and the pass refuses it.

    **The test for "names a competition" is the underscore, and that is not a
    string trick — it is the shape #3446 built.** The bare prefixes it writes
    (``soccer``) are exactly the values with no ``_``, and the precise keys
    (``soccer_england_efl_cup``) are exactly the values with one. A sport whose
    top-level key legitimately carries no suffix would report ``None`` here and
    be treated as "knows nothing", which is the refusing direction for a
    collision and the admitting direction for a split — i.e. it degrades to the
    behaviour of having no guard at all, never to a wrong merge that the guard
    would otherwise have caught.
    """
    if not external_id:
        return None
    from app.utils.sport_keys import get_sport_key_from_ticker

    sport_key = get_sport_key_from_ticker(external_id)
    if not sport_key or "_" not in sport_key:
        return None
    return sport_key


# The Kalshi tennis series that price the MATCH ITSELF — who wins it. Everything
# else carrying a match segment (set winners, exact score, game totals, game and
# set handicaps) is a PROP *about* a match, and a prop is not evidence that a
# match exists.
_KALSHI_TENNIS_MATCH_SERIES = (
    "kxatpmatch", "kxwtamatch",
    "kxatpchallengermatch", "kxwtachallengermatch",
    "kxatpdoubles", "kxwtadoubles",
    "kxatpchallengerdoubles", "kxwtachallengerdoubles",
    "kxatpgame", "kxwtagame",
)


def is_kalshi_tennis_prop_ticker(external_id: Optional[str]) -> bool:
    """True for a Kalshi tennis market that is a PROP about a match.

    Q435. This exists to answer one question — *may this market invent an
    Event?* — and the answer for a prop is no.

    Measured on production 2026-08-29: event 15295024, "Alexander Bublik vs
    Jeffrey John Wolf", commence 00:00Z, `commence_time_source='kalshi_ticker'`,
    was auto-created by a `KXATPSETWINNER` / `KXATPEXACTMATCH` pair *while event
    15293809 for the same match already existed* from the Odds API and was the
    row the US Open draw register pinned. A set-3-winner market manufactured a
    second identity for a match it does not decide, and the four props then
    rendered on a page nothing links to.

    Refusing the create is not a loosening in the other direction either: the
    prop is not absorbed into anything, it simply stays unlinked until its own
    match segment resolves (``kalshi_match_segment_key`` + the reconciliation in
    ``tasks/prediction_market_matching``) or the match-winner market brings the
    event into existence. An honestly unlinked prop is visible and reversible; a
    twin event is neither, which is the same ledger ruling 048 balances.
    """
    if not kalshi_match_segment_key(external_id):
        return False
    lowered = str(external_id).strip().lower()
    return not lowered.startswith(_KALSHI_TENNIS_MATCH_SERIES)


def is_kalshi_match_segment_ticker(external_id: Optional[str]) -> bool:
    """True when this ticker carries a Kalshi tennis MATCH SEGMENT.

    Q504-b. The segment token — ``26AUG30FERMUS`` — is Kalshi's own event key
    for one match, and every market it prices (winner, set winners, exact score,
    game totals, game spreads) repeats it verbatim. That is what
    ``kalshi_match_segment_key`` reads, and it is why the Q435 reconciler may
    link these markets to each other's event without comparing a single name.

    **The date in that token is the tournament segment's date, not the match's.**
    Measured on production 2026-09-01: ``KXATPMATCH-26AUG30FERMUS`` and its five
    prop siblings all say ``26AUG30``; Fery actually played Musetti on
    2026-09-01, 48h later. Kalshi mints the segment when the draw is published
    and never re-dates it when the match is scheduled.

    So a date-conflict test applied to one of these markets is not answering
    "is this the same match?" — the segment token already answered that, with an
    id — it is measuring the gap between a draw date and a play date and calling
    it a mislink. This predicate names the class so the *unlink* arms can decline
    to second-guess an id-anchored link. It deliberately does NOT relax the
    name-anchored LINK path: a market that has no segment sibling to vouch for it
    still has to earn its event the hard way.
    """
    return kalshi_match_segment_key(external_id) is not None


def kalshi_game_teams(external_id: Optional[str]) -> Optional[str]:
    """Return the uppercase TEAM-code of a Kalshi game ticker (the game-id with
    its date + optional HHMM stripped), or None when absent.

    Examples:
        "KXNCAAMBGAME-26FEB22IOWAWIS" → "IOWAWIS"
        "KXNBAMENTION-26FEB20BOSGSW"  → "BOSGSW"   (same teams, diff date)
        "KXMLBGAME-26APR291840COLCIN" → "COLCIN"
    """
    if not external_id:
        return None
    m = _KALSHI_GAME_TEAMS_RE.search(external_id)
    return m.group(1).upper() if m else None


def filter_foreign_game_markets(markets, event_date):
    """Defense-in-depth: keep only the markets belonging to the event's TRUE
    Kalshi game.

    A matching-pass gap can set a market's ``event_id`` to a DIFFERENT game's
    event (the settled-page "foreign props" bug). The signal is the ticker
    TEAM-code: foreign markets carry a different matchup's team-code. The event's
    true team-code(s) are those whose ticker DATE matches ``event_date``; markets
    whose team-code is not in that set are dropped. Team-code is used (not the
    full date+teams game-id) so that legitimate same-matchup markets with a
    shifted resolution-date ticker (e.g. ``KXNBAMENTION`` dated +1 day) are kept.
    Markets with no parseable team-code (Polymarket / non-dated) are always kept.
    That sentence is a CONTRACT WITH THE PARSER, not an observation about the
    data, and until #3198 the parser did not honour it: a Polymarket 64-hex
    condition id would yield an invented team-code, this filter would read it as
    a second game on the page, and real markets were deleted. See
    `_KALSHI_GAME_TEAMS_RE` — the token must now start at a hyphen segment and
    carry a real month, which is what "Kalshi ticker" means here.

    Fail-open by design: if ``event_date`` is unknown, only one team-code is
    present, or NO linked team-code's ticker date matches the event date (e.g. a
    timezone roll on a late game), return ``markets`` unchanged — never empty a
    page on ambiguity.
    """
    if not event_date:
        return markets
    info = []  # (market, team_code, ticker_date_matches_event)
    for m in markets:
        ext = getattr(m, "external_id", None)
        tc = kalshi_game_teams(ext)
        date_match = False
        if tc:
            d = extract_game_date_from_ticker(ext or "")
            date_match = bool(d) and d.date() == event_date
        info.append((m, tc, date_match))

    team_codes = {tc for _, tc, _ in info if tc}
    if len(team_codes) <= 1:
        return markets

    true_codes = {tc for _, tc, dm in info if tc and dm}
    if not true_codes:
        return markets  # fail-open — can't establish the true game
    return [m for m, tc, _ in info if tc is None or tc in true_codes]


def filter_shadowed_futures_markets(markets):
    """Keep a season-long Kalshi market off one game's page (#2231).

    Drops exactly the rows the matcher's Phase 1.5 pass would unlink, by the
    same two tests: a Kalshi ticker whose game prefix is shadowed by a longer
    futures prefix (the Home Run Derby under ``kxmlbhr``, a division winner
    under ``kxnbapa``), and a name that is not one game's. That pass reads
    ``status='open'`` rows only, so a resolved one keeps its ``event_id`` and
    was still served on the finished game's page (#2362).

    Nothing wider. "Not game-level" alone would take every market linked by
    name under a ticker with no game prefix at all (``kxboxing`` bouts), and the
    ticker test alone would take a per-game prop mis-filed in the futures map,
    as ``kxnbaptsleader`` once was. Nothing is unlinked or written here: this
    only decides what one page serves.
    """
    kept = []
    for market in markets:
        ticker = getattr(market, "external_id", None)
        name = getattr(market, "name", None)
        if (
            getattr(market, "source", None) == "kalshi"
            and isinstance(ticker, str)
            and is_kalshi_shadowed_futures_ticker(ticker)
            and not is_game_level_market(
                name if isinstance(name, str) else "", external_id=ticker
            )
        ):
            continue
        kept.append(market)
    return kept


# #8884 — Kalshi suffixes a doubleheader's team-code with its game number:
# `KXMLBGAME-26SEP251305CHCBOSG1` / `…26SEP251805CHCBOSG2`. Baseball only: an
# esports team-code can end in a G-digit on its own (`FNCG2` is Fnatic v G2).
_DOUBLEHEADER_GAME_NUMBER_RE = re.compile(r"G([1-9])$")


def kalshi_doubleheader_game_number(external_id: Optional[str]) -> Optional[int]:
    """The doubleheader game number a Kalshi baseball ticker names, or None.

    Examples:
        "KXMLBGAME-26SEP251305CHCBOSG1" → 1
        "KXMLBF5-26SEP251805CHCBOSG2"   → 2
        "KXMLBGAME-26SEP251910CHCBOS"   → None
    """
    tc = kalshi_game_teams(external_id)
    if not tc:
        return None
    m = _DOUBLEHEADER_GAME_NUMBER_RE.search(tc)
    return int(m.group(1)) if m else None


def own_doubleheader_game_numbers(markets, event_date) -> set[int]:
    """The doubleheader game numbers an event's LINKED Kalshi markets name on
    the event's own date. The HHMM in these tickers is not a discriminator —
    one game-2 carried `1735`, `1805` and `1910` on 2026-09-25 as its start
    moved — so the game number is the only id that tells the two games apart."""
    out: set[int] = set()
    if not event_date:
        return out
    for m in markets:
        ext = getattr(m, "external_id", None)
        n = kalshi_doubleheader_game_number(ext)
        if n is None:
            continue
        d = extract_game_date_from_ticker(ext or "")
        if d and d.date() == event_date:
            out.add(n)
    return out


def is_other_doubleheader_game(external_id: Optional[str], own_numbers: set[int]) -> bool:
    """True when the ticker names a doubleheader game this event is NOT.

    Fail-open: an event whose linked markets name no game number, or name both
    (already contaminated — nothing to anchor on), refuses nothing, and a
    ticker with no game number is never refused."""
    if len(own_numbers) != 1:
        return False
    n = kalshi_doubleheader_game_number(external_id)
    return n is not None and n not in own_numbers


# Combat fight-winner market names carry a leading CARD prefix that defeats the
# anchored matchup regexes, so "A vs B" never parses out. Three observed shapes:
#   "329: Saint-Denis vs Pimblett"            (bare sport_id number)
#   "UFC 329: McGregor vs Holloway"           (numbered card)
#   "Fight Night: Ricci vs Kline"             ("UFC "? + "Fight Night")
# Stripping the prefix leaves the bare "A vs B" that _BARE_MATCHUP_RE handles.
# Applied ONLY when the ticker is a combat fight ticker, so blast radius is nil
# for team-sport markets.
_COMBAT_CARD_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"\d+"                              # bare sport_id number ("329:")
    r"|UFC\s*#?\s*\d{2,4}"             # numbered UFC card ("UFC 329")
    r"|(?:UFC\s*)?Fight\s*Night"      # "Fight Night" / "UFC Fight Night"
    r")\s*:\s*",
    re.IGNORECASE,
)


def strip_combat_card_prefix(market_name: Optional[str]) -> str:
    """Drop a leading combat CARD prefix ("329:", "UFC 329:", "Fight Night:")
    so the residual is the bare "A vs B" matchup. No-op when absent."""
    if not market_name:
        return ""
    return _COMBAT_CARD_PREFIX_RE.sub("", market_name).strip()


def extract_matchup_with_ticker_fallback(
    market_name: str,
    external_id: Optional[str] = None,
) -> Optional[MatchupInfo]:
    """
    Extract matchup from market name, falling back to Kalshi ticker parsing.

    This is the primary entry point for the matching task. It tries:
    1. Name-based extraction via extract_matchup()
    2. Ticker-based team extraction via extract_teams_from_ticker()

    For game props (format_type="game_prop"), the name-based extraction often
    yields abbreviated team names ("WSH Capitals") that fail SQL ILIKE matching
    against full event team names ("Washington Capitals"). When a ticker is
    available, we override with ticker-derived mascot names ("Capitals") which
    ILIKE-match reliably.
    """
    matchup = extract_matchup(market_name, external_id=external_id)

    if matchup and external_id:
        ticker_teams = extract_teams_from_ticker(external_id)
        if ticker_teams:
            # Ticker-derived team names (mascots like "Athletics", "Phillies")
            # are more reliable for ILIKE matching than Kalshi's market names
            # which use abbreviations ("A's", "Chicago WS").
            matchup.team_a = ticker_teams[0]
            matchup.team_b = ticker_teams[1]
            if matchup.format_type != "game_prop":
                matchup.format_type = "ticker_parsed"

    if matchup:
        return matchup

    # Combat fallback: a fight-winner name like "329: A vs B" or
    # "Fight Night: A vs B" fails the anchored name regexes AND has no team
    # abbrevs in the ticker map. Strip the card prefix and retry so both the
    # live blend paths (match/poll) AND the backfill carry kalshi into the
    # fight's win_probability_sources (the [[blend_gate_vs_link]] pattern —
    # the market links fine, but the blend needs the matchup too).
    if is_combat_fight_ticker(external_id) and market_name:
        stripped = strip_combat_card_prefix(market_name)
        if stripped and stripped != market_name:
            matchup = extract_matchup(stripped, external_id=external_id)
            if matchup:
                return matchup

    # Fallback: parse team abbreviations from Kalshi ticker
    if external_id:
        ticker_teams = extract_teams_from_ticker(external_id)
        if ticker_teams:
            team_a, team_b = ticker_teams
            return MatchupInfo(
                team_a=team_a,
                team_b=team_b,
                yes_team=team_a,
                format_type="ticker_parsed",
            )

    return None


# Common 2-4 letter city/team abbreviations used by Kalshi in market names.
# Maps abbreviation → full city name for ILIKE expansion.
_CITY_ABBREV_TO_NAME: dict[str, str] = {
    "atl": "Atlanta", "bos": "Boston", "bkn": "Brooklyn", "cha": "Charlotte",
    "chi": "Chicago", "cle": "Cleveland", "dal": "Dallas", "den": "Denver",
    "det": "Detroit", "hou": "Houston", "ind": "Indiana", "lac": "Clippers",
    "lal": "Lakers", "mem": "Memphis", "mia": "Miami", "mil": "Milwaukee",
    "min": "Minnesota", "nop": "New Orleans", "nyk": "New York",
    "okc": "Oklahoma City", "orl": "Orlando", "phi": "Philadelphia",
    "phx": "Phoenix", "por": "Portland", "sac": "Sacramento",
    "sas": "San Antonio", "tor": "Toronto", "uta": "Utah", "was": "Washington",
    "wsh": "Washington", "nj": "New Jersey", "sf": "San Francisco",
    "sea": "Seattle", "pit": "Pittsburgh", "buf": "Buffalo", "bal": "Baltimore",
    "gb": "Green Bay", "kc": "Kansas City", "ne": "New England",
    "tb": "Tampa Bay", "car": "Carolina", "cin": "Cincinnati",
    "jax": "Jacksonville", "ten": "Tennessee", "no": "New Orleans",
    "lv": "Las Vegas", "la": "Los Angeles", "ny": "New York",
    "stl": "St. Louis", "sd": "San Diego", "oak": "Oakland",
    "col": "Colorado", "ana": "Anaheim", "van": "Vancouver",
    "cgy": "Calgary", "edm": "Edmonton", "wpg": "Winnipeg",
    "ott": "Ottawa", "mtl": "Montreal",
}


# Last words that are an INSTITUTIONAL SUFFIX, not a nickname. The mascot rule
# below takes the last word of a multi-word name as a search term, on the theory
# that "WSH Capitals" should also find "Washington Capitals". A suffix breaks
# that theory: "Missouri State" yields "%State%", which is every state school in
# the country. That matters because the candidate query is `LIMIT 20 ORDER BY
# commence_time` — measured on production 2026-08-30, "Missouri State vs. Texas
# A&M" filled all twenty slots with unrelated state schools and its own event
# (14793413, five days out) never made the list, so the market found no event at
# all. "United", "City" and "Town" do the same to English football.
_INSTITUTIONAL_SUFFIXES = frozenset({
    "state", "united", "city", "town", "college", "university",
    "athletic", "athletics", "club", "academy", "county",
})


_KALSHI_NAME_ALIASES: dict[str, list[str]] = {
    "a's": ["Athletics"],
    "chicago ws": ["White Sox"],
    "los angeles a": ["Angels"],
    "los angeles d": ["Dodgers"],
    "ny yankees": ["Yankees"],
    "ny mets": ["Mets"],
    "chi cubs": ["Cubs"],
}


def _build_venue_partner_search_terms() -> dict[str, tuple[str, ...]]:
    """Map lowercased whole club spellings to their alternate venue/league forms (#13238)."""
    from app.utils.venue_club_spellings import (
        LEAGUE_CLUB_SPELLINGS,
        VENUE_CLUB_SPELLINGS,
    )

    display_by_lower: dict[str, str] = {}
    adj: dict[str, set[str]] = {}
    all_pairs: list[tuple[str, str]] = list(VENUE_CLUB_SPELLINGS.items())
    for league_map in LEAGUE_CLUB_SPELLINGS.values():
        all_pairs.extend(league_map.items())
    for left, right in all_pairs:
        l_low = left.strip().lower()
        r_low = right.strip().lower()
        if not l_low or not r_low or l_low == r_low:
            continue
        display_by_lower.setdefault(l_low, left.strip())
        display_by_lower.setdefault(r_low, right.strip())
        adj.setdefault(l_low, set()).add(r_low)
        adj.setdefault(r_low, set()).add(l_low)

    out: dict[str, tuple[str, ...]] = {}
    for start in adj:
        visited: set[str] = {start}
        queue = [start]
        while queue:
            cur = queue.pop(0)
            for nxt in adj.get(cur, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append(nxt)
        partners = tuple(
            sorted(
                (
                    display_by_lower[node]
                    for node in visited
                    if node != start
                    and len(node) >= 4
                    and node not in _INSTITUTIONAL_SUFFIXES
                ),
                key=str.lower,
            )
        )
        if partners:
            out[start] = partners
    return out


_VENUE_PARTNER_SEARCH_TERMS: dict[str, tuple[str, ...]] = (
    _build_venue_partner_search_terms()
)

#: The two spellings of one school's state, each with the other (#13834).
_HAWAII_SPELLINGS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bHawaii\b", re.IGNORECASE), "Hawai'i"),
    (re.compile(r"\bHawai['\u2018\u2019\u02bb]i\b", re.IGNORECASE), "Hawaii"),
)


def _expand_team_search_terms(team: str) -> list[str]:
    """Generate multiple ILIKE-friendly search terms from a team name.

    Handles:
    - Kalshi name aliases ("A's" → "Athletics", "Chicago WS" → "White Sox")
    - Exact venue/league whole-name partner spellings ("Olimpia Milano" →
      "Pallacanestro Olimpia Milano", "Bayern Munich" → "FC Bayern München")
    - Hyphen-to-space team spellings ("Maccabi Tel-Aviv" → "Maccabi Tel Aviv")
    - Abbreviated names ("WSH Capitals" → also search "Capitals")
    - City abbreviations ("MIN" → also search "Minnesota")
    - City-only names ("Pittsburgh" → already matches "Pittsburgh Pirates")
    - College "St." abbreviation ("Ball St." → also search "Ball State")
    - Hawaii with and without its mark ("Hawaii" → also search "Hawai'i")

    Returns [original] plus expanded terms.
    """
    terms = [team]

    # Kalshi-specific name aliases
    alias_terms = _KALSHI_NAME_ALIASES.get(team.lower())
    if alias_terms:
        terms.extend(alias_terms)

    partner_terms = _VENUE_PARTNER_SEARCH_TERMS.get(team.strip().lower())
    if partner_terms:
        for partner in partner_terms:
            if partner not in terms:
                terms.append(partner)

    if "-" in team:
        dehyphenated = " ".join(team.replace("-", " ").split())
        if dehyphenated and dehyphenated not in terms:
            terms.append(dehyphenated)

    words = team.split()

    # Multi-word: extract mascot (last word) if long enough, unless that word is
    # an institutional suffix rather than a nickname (see
    # _INSTITUTIONAL_SUFFIXES — "%State%" is not a search, it is a census).
    if len(words) >= 2:
        mascot = words[-1]
        if (
            len(mascot) >= 5
            and mascot != team
            and mascot.lower() not in _INSTITUTIONAL_SUFFIXES
        ):
            terms.append(mascot)

    # Single short word or abbreviation: try city lookup
    if len(words) == 1 and len(team) <= 4:
        expanded = _CITY_ABBREV_TO_NAME.get(team.lower())
        if expanded:
            terms.append(expanded)

    # #13834: our rows print "Hawai'i", Kalshi and Polymarket print "Hawaii", and
    # neither ILIKE reaches the other. Both spellings, for the short name and the
    # full one. Only what is LOOKED AT widens; the name gate decides as before.
    for spelled, other in _HAWAII_SPELLINGS:
        variant = spelled.sub(other, team)
        if variant not in terms:
            terms.append(variant)

    # College feeds write a trailing "State" as "St.", and "%Ball St.%" matches
    # no event row that has ever existed. Add the expansion as its own term.
    # Deliberately AFTER the mascot rule above: that rule reads the original
    # name, whose last word is "St." (under its 5-char floor), so the bare
    # "%State%" — which would drag in every state school — is never emitted.
    state_expanded = _expand_trailing_state_abbrev(team)
    if state_expanded != team and state_expanded not in terms:
        terms.append(state_expanded)

    # #13142: The Odds API writes US college "State" as "St" ("New Mexico St Aggies",
    # "Oklahoma St Cowgirls") and "North Carolina State" as "NC State", while
    # Polymarket writes the full spelling ("New Mexico State Aggies",
    # "North Carolina State Wolfpack"). Emit the symmetric SQL retrieval variant
    # in both directions so `_find_matching_event` retrieves the anchored Odds API
    # row before falling through to minting an id-less duplicate.
    # #14248: start from the expanded spelling so "Youngstown St." also
    # retrieves "Youngstown St Penguins".
    for variant in _college_state_search_variants(state_expanded):
        if variant not in terms:
            terms.append(variant)

    # A doubles pair in the other venue's spelling (#8722). Polymarket writes
    # "Alcaraz/Mensik", Kalshi "Alcaraz / Mensik", and "%Alcaraz/Mensik%" never
    # retrieves the Kalshi row, so the name gate (which now reads both as one
    # side) is never even asked. Both spellings, never a bare surname: the pair
    # is the identity, and "%Mensik%" is every singles match he plays.
    if "/" in team:
        for spelling in (
            _PAIR_SLASH_SPELLING_RE.sub("/", team),
            _PAIR_SLASH_SPELLING_RE.sub(" / ", team),
        ):
            if spelling not in terms:
                terms.append(spelling)

    return terms


_COLLEGE_STATE_WORD_RE = re.compile(r"(?<=\S)\s+State(?=\s|$)", re.IGNORECASE)
_COLLEGE_ST_MID_RE = re.compile(r"(?<=\S)\s+St\.?(?=\s+\S)", re.IGNORECASE)
_COLLEGE_NC_STATE_RE = re.compile(r"^NC\s+St(?:ate|\.)?(?=\s|$)", re.IGNORECASE)
_COLLEGE_NORTH_CAROLINA_STATE_RE = re.compile(
    r"^North\s+Carolina\s+St(?:ate|\.)?(?=\s|$)", re.IGNORECASE
)
_WBB_COWBOYS_RE = re.compile(r"\bCowboys\b", re.IGNORECASE)
_WBB_COWGIRLS_RE = re.compile(r"\bCowgirls\b", re.IGNORECASE)


def wbb_mascot_variants(team: str) -> list[str]:
    """Swap gendered ``Cowboys`` <-> ``Cowgirls`` mascots for WBB retrieval (#13142).

    Consumed ONLY when the market is identified as women's college basketball so
    men's ``basketball_ncaab`` Cowboys rows are never retrieved by a women's name.
    """
    if not team:
        return []
    variants: list[str] = []
    if _WBB_COWBOYS_RE.search(team):
        swapped = _WBB_COWBOYS_RE.sub("Cowgirls", team)
        if swapped != team:
            variants.append(swapped)
    if _WBB_COWGIRLS_RE.search(team):
        swapped = _WBB_COWGIRLS_RE.sub("Cowboys", team)
        if swapped != team and swapped not in variants:
            variants.append(swapped)
    return variants


def normalize_wbb_mascot(team: Optional[str]) -> str:
    """Normalize ``Cowboys`` -> ``Cowgirls`` strictly inside WBB comparison (#13142)."""
    if not team:
        return ""
    return _WBB_COWBOYS_RE.sub("Cowgirls", team)
_COLLEGE_SAINT_PREFIX_RE = re.compile(
    r"(?:^|\b(?:Mount|Mt\.?|of|the|College|University))\s+St\.?\b",
    re.IGNORECASE,
)


def _college_state_search_variants(team: str) -> list[str]:
    """Return symmetric college ``State``/``St`` and ``NC State`` retrieval variants (#13142)."""
    variants: list[str] = []
    if _COLLEGE_NORTH_CAROLINA_STATE_RE.search(team):
        variants.append(_COLLEGE_NORTH_CAROLINA_STATE_RE.sub("NC State", team, count=1))
    elif _COLLEGE_NC_STATE_RE.search(team):
        variants.append(
            _COLLEGE_NC_STATE_RE.sub("North Carolina State", team, count=1)
        )

    if _COLLEGE_STATE_WORD_RE.search(team):
        variants.append(_COLLEGE_STATE_WORD_RE.sub(" St", team))
    elif _COLLEGE_ST_MID_RE.search(team) and not _COLLEGE_SAINT_PREFIX_RE.search(team):
        variants.append(_COLLEGE_ST_MID_RE.sub(" State", team))

    return [v for v in variants if v and v != team]


_PAIR_SLASH_SPELLING_RE = re.compile(r"\s*/\s*")


# ── Ticker fragment extraction for college team disambiguation ────────────
# Unlike extract_teams_from_ticker() which maps abbreviations to known pro
# team names, this function returns RAW abbreviation fragments for fuzzy
# matching against event team names. Useful for NCAAB/NCAAF where there are
# hundreds of teams and maintaining a complete abbreviation map is impractical.

_TICKER_FRAGMENT_RE = re.compile(
    r'^([a-z]+)-(\d{2}[a-z]{3}\d{1,2})\d*([a-z]+)$',
    re.IGNORECASE,
)


def extract_ticker_fragments(external_id: str) -> Optional[tuple[str, str, str]]:
    """
    Extract raw abbreviation fragments and sport prefix from a Kalshi game ticker.

    Unlike extract_teams_from_ticker() which maps to known team names, this
    returns the raw abbreviation strings for fuzzy matching against event team
    names. Useful for college sports where maintaining a full abbreviation map
    is impractical.

    Example: "KXNCAABGAME-26FEB21STACAL" → ("STA", "CAL", "basketball_ncaab")

    Returns (abbrev_a, abbrev_b, sport_prefix) or None if parsing fails.
    """
    if not external_id:
        return None

    # Must be a game ticker
    if not is_kalshi_game_level_ticker(external_id):
        return None

    m = _TICKER_FRAGMENT_RE.match(external_id)
    if not m:
        return None

    sport_ticker_prefix = m.group(1).lower()
    teams_str = m.group(3).upper()

    if len(teams_str) < 4:  # Need at least 2+2 chars
        return None

    # Get sport prefix from ticker
    sport_prefix = get_sport_prefix_from_ticker(external_id)
    if not sport_prefix:
        return None

    # Try splitting into two abbreviations (2+rest, 3+rest)
    # Prefer 3+3 for NCAAB/NCAAF, then 3+2, 2+3, 2+2
    for split_at in (3, 2):
        if split_at >= len(teams_str):
            continue
        abbrev_a = teams_str[:split_at]
        abbrev_b = teams_str[split_at:]
        if 2 <= len(abbrev_b) <= 4:
            return (abbrev_a, abbrev_b, sport_prefix)

    return None


def combat_fighter_abbrevs(external_id: Optional[str]) -> Optional[tuple[str, str]]:
    """The two fighter abbreviations from a combat FIGHT-winner ticker.

    A UFC/boxing bout ticker encodes both fighters as a concatenated trailing
    token, e.g. ``KXUFCFIGHT-26JUL11SAIPIM`` -> ``("sai", "pim")``. This is the
    ONLY reliable in-ticker signal of the opponent when a fight-winner market's
    name degenerates to a single competitor (each per-fighter sub-market names
    just its own fighter). Lowercased; None when the ticker isn't a combat fight
    ticker or the token can't be split into two abbreviations.

    Honest-unknown by construction: it returns the raw abbrevs, never a guessed
    name — resolving abbrev -> fighter is the registry's job (see
    ``_resolve_combat_opponent`` in the matching task), which refuses to guess.
    """
    if not is_combat_fight_ticker(external_id):
        return None
    # Parse the trailing concat-abbrev token directly. NOTE: we can't route
    # through extract_ticker_fragments() — its is_kalshi_game_level_ticker() gate
    # rejects kxboxing (a pre-existing quirk), even though is_combat_fight_ticker
    # accepts it. _TICKER_FRAGMENT_RE matches both combat prefixes fine.
    m = _TICKER_FRAGMENT_RE.match(external_id)
    if not m:
        return None
    token = m.group(3).lower()
    if len(token) < 4:  # need at least 2+2
        return None
    # Prefer a 3+rest split (both fighter abbrevs are 3 chars in practice), then
    # 2+rest, matching extract_ticker_fragments' length bounds.
    for split_at in (3, 2):
        if split_at >= len(token):
            continue
        a, b = token[:split_at], token[split_at:]
        if 2 <= len(b) <= 4:
            return (a, b)
    return None


def _score_fragment_match(
    abbrev_a: str, abbrev_b: str,
    home_team: str, away_team: str,
) -> int:
    """
    Score how well two ticker abbreviation fragments match event team names.

    Checks if each abbreviation matches the start of any word in either team
    name (case-insensitive). Returns 0, 1, or 2 (number of fragments matched).
    Both fragments must match DIFFERENT teams to score 2.
    """
    def _fragment_matches_team(abbrev: str, team_name: str) -> bool:
        abbrev_lower = abbrev.lower()
        words = team_name.lower().split()
        return any(w.startswith(abbrev_lower) for w in words)

    a_home = _fragment_matches_team(abbrev_a, home_team)
    a_away = _fragment_matches_team(abbrev_a, away_team)
    b_home = _fragment_matches_team(abbrev_b, home_team)
    b_away = _fragment_matches_team(abbrev_b, away_team)

    score = 0
    # Fragment A matches one team and fragment B matches the OTHER team
    if (a_home and b_away) or (a_away and b_home):
        score = 2
    elif a_home or a_away:
        score += 1
        if b_home or b_away:
            score += 1  # Both match but same team — still count
    elif b_home or b_away:
        score += 1

    return score


# ── Time window for event matching ───────────────────────────────────────────

# Maximum time difference between market commence_time and event commence_time
MAX_TIME_DELTA = timedelta(hours=48)

# Maximum time before game start to match (don't match markets for games
# that started long ago unless they're still live)
MAX_PAST_GAME_DELTA = timedelta(hours=6)

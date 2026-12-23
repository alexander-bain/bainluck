"""
League classification for personalization and highlights.

Centralizes league metadata: pro vs college, Power 4 conference membership,
and league class (pro_major, pro_minor, college, international, other).
"""

import re

# League class: how we categorize each sport_key for scoring purposes.
# "pro_major"    — NFL, NBA, MLB, NHL, WNBA, top international soccer
# "pro_minor"    — XFL, CFL, UFL, AHL, etc.
# "college"      — NCAAF, NCAAB, WNCAAB (further refined by team for Power 4)
# "international"— EPL, La Liga, etc. (non-US pro leagues)
# "other"        — anything not explicitly listed
LEAGUE_CLASS: dict[str, str] = {
    # US Pro Major
    "americanfootball_nfl": "pro_major",
    "basketball_nba": "pro_major",
    "baseball_mlb": "pro_major",
    "icehockey_nhl": "pro_major",
    "basketball_wnba": "pro_major",
    # US College
    "americanfootball_ncaaf": "college",
    "basketball_ncaab": "college",
    "basketball_wncaab": "college",
    # US Pro Minor
    "americanfootball_cfl": "pro_minor",
    "americanfootball_xfl": "pro_minor",
    "americanfootball_ufl": "pro_minor",
    "icehockey_ahl": "pro_minor",
    "basketball_nbl": "pro_minor",
    "basketball_euroleague": "pro_minor",
    # International (top soccer leagues)
    "soccer_epl": "international",
    "soccer_spain_la_liga": "international",
    "soccer_uefa_champs_league": "international",
    "soccer_germany_bundesliga": "international",
    "soccer_italy_serie_a": "international",
    "soccer_france_ligue_one": "international",
    "soccer_usa_mls": "international",
    "soccer_uefa_europa_league": "international",
    "soccer_mexico_ligamx": "international",
    "soccer_brazil_serie_a": "international",
    # MMA/Boxing
    "mma_mixed_martial_arts": "pro_major",
    "boxing_boxing": "pro_major",
    # International soccer (additional)
    "soccer_fifa_world_cup": "international",
    "soccer_brazil_campeonato": "international",
    "soccer_conmebol_copa_libertadores": "international",
    "soccer_netherlands_eredivisie": "international",
    "soccer_portugal_primeira_liga": "international",
    "soccer_efl_champ": "international",
    "soccer_fa_cup": "international",
    "soccer_uefa_europa_conference_league": "international",
    "soccer_england_league1": "pro_minor",
    "soccer_england_league2": "pro_minor",
    # Olympics
    "icehockey_olympics": "international",
    "basketball_olympics": "international",
    "soccer_olympics": "international",
    "fieldhockey_olympics": "international",
    "curling_olympics": "international",
    # Rugby
    "rugby_nrl": "international",
    "rugbyleague_nrl": "international",
    "rugbyunion_six_nations": "international",
    # Aussie Rules
    "aussierules_afl": "international",
    # Cricket
    "cricket_t20_world_cup": "international",
    "cricket_icc_world_cup": "international",
    "cricket_international_t20": "international",
    "cricket_test_match": "international",
    # Tennis Grand Slams
    "tennis_us_open": "pro_major",
    "tennis_french_open": "pro_major",
    "tennis_wimbledon": "pro_major",
    "tennis_australian_open": "pro_major",
    "tennis_atp_aus_open_singles": "pro_major",
    "tennis_wta_aus_open_singles": "pro_major",
    # Golf Majors
    "golf_masters_tournament_winner": "pro_major",
    "golf_pga_championship_winner": "pro_major",
    "golf_us_open_winner": "pro_major",
    "golf_the_open_championship_winner": "pro_major",
    "golf_pga": "pro_major",
    # Lower-tier hockey
    "icehockey_liiga": "pro_minor",
    "icehockey_sweden_hockey_league": "pro_minor",
    "icehockey_sweden_allsvenskan": "pro_minor",
}

# Power 4 conferences (SEC, Big Ten, Big 12, ACC) — ~67 schools.
# Used to distinguish Power 4 vs mid-major college teams in highlights scoring.
POWER_4_TEAMS: set[str] = {
    # SEC (16)
    "Alabama", "Arkansas", "Auburn", "Florida", "Georgia",
    "Kentucky", "LSU", "Mississippi State", "Missouri", "Oklahoma",
    "Ole Miss", "South Carolina", "Tennessee", "Texas",
    "Texas A&M", "Vanderbilt",
    # Big Ten (18)
    "Illinois", "Indiana", "Iowa", "Maryland", "Michigan",
    "Michigan State", "Minnesota", "Nebraska", "Northwestern",
    "Ohio State", "Oregon", "Penn State", "Purdue", "Rutgers",
    "UCLA", "USC", "Washington", "Wisconsin",
    # Big 12 (16)
    "Arizona", "Arizona State", "Baylor", "BYU", "UCF",
    "Cincinnati", "Colorado", "Houston", "Iowa State", "Kansas",
    "Kansas State", "Oklahoma State", "TCU", "Texas Tech",
    "Utah", "West Virginia",
    # ACC (17)
    "Boston College", "Cal", "Clemson", "Duke", "Florida State",
    "Georgia Tech", "Louisville", "Miami", "NC State",
    "North Carolina", "Notre Dame", "Pitt", "SMU", "Stanford",
    "Syracuse", "Virginia", "Virginia Tech", "Wake Forest",
}

# Lowercased set for fast fuzzy matching
_POWER_4_LOWER: set[str] = {name.lower() for name in POWER_4_TEAMS}

_POWER_4_ALIASES: dict[str, str] = {
    "california": "cal",
}

_AMBIGUOUS_NON_POWER_4_RE = re.compile(
    r"\b(?:"
    r"northwestern state|miami\s*\(?(?:oh|ohio)\)?|california baptist|southern california college"
    r"|central arkansas|arkansas state|arkansas[-\s]pine bluff"
    r"|alabama state|alabama a&m|south alabama|auburn montgomery"
    r"|florida gulf coast|florida international|florida atlantic|florida a&m|north florida|south florida"
    r"|georgia state|georgia southern|west georgia"
    r"|eastern kentucky|western kentucky|northern kentucky|kentucky state"
    r"|missouri state|southeast missouri|missouri[-\s]st\.?\s*louis|missouri[-\s]kansas city"
    r"|tennessee state|tennessee tech|east tennessee|middle tennessee|tennessee[-\s]martin"
    r"|north texas|texas state|texas southern|east texas a&m|texas a&m[-\s](?:corpus|commerce)|texas rio grande valley"
    r"|northern illinois|southern illinois|eastern illinois|western illinois|illinois state"
    r"|central michigan|eastern michigan|western michigan"
    r"|indiana state|southern indiana|purdue fort wayne|northern iowa"
    r"|eastern washington|george washington|washington state|washington adventist"
    r"|oregon state|colorado state|colorado christian|northern colorado"
    r"|utah state|utah tech|utah valley|southern utah|cal state|cal poly|northern arizona"
    r"|virginia military|virginia state|north carolina a&t|north carolina central|western carolina"
    r"|south carolina state|minnesota state|wisconsin[-\s](?:green bay|milwaukee)"
    r"|maryland eastern shore|loyola maryland|houston christian|sam houston|usc upstate|kansas city"
    r")\b"
)


def get_league_class(sport_key: str) -> str:
    """Get league classification for a sport key.

    Returns one of: "pro_major", "pro_minor", "college", "international", "other".
    """
    return LEAGUE_CLASS.get(sport_key, "other")


# Ruling 645 (#14727): leagues the product does not promote. A surface that
# picks games for a reader leaves these out. A reader who looks for one still
# finds it: search, the team's page, the game's own page, a followed team, a
# pin, the Sports lists.
# Its own set, not a LEAGUE_CLASS value: "pro_minor" is a ranking class that
# also holds leagues this ruling does not name, and Mestis was never in it.
NOT_PROMOTED_SPORT_KEYS: frozenset[str] = frozenset(
    {"icehockey_ahl", "icehockey_liiga", "icehockey_mestis"}
)


def is_not_promoted_league(sport_key: str | None) -> bool:
    """True when ruling 645 says this league's games are never promoted."""
    if not isinstance(sport_key, str):
        return False
    return sport_key.strip().lower() in NOT_PROMOTED_SPORT_KEYS


SPORT_CATEGORY_VALID_LEAGUES: dict[str, set[str]] = {
    "basketball": {"NBA", "WNBA", "NCAAB", "WNCAAB", "EUROLEAGUE"},
    "football": {"NFL", "NCAAF", "CFL", "XFL", "UFL"},
    "baseball": {"MLB", "NCAA_BASEBALL"},
    "hockey": {"NHL", "AHL"},
    "soccer": {
        "EPL", "UCL", "EUROPA", "LA_LIGA", "BUNDESLIGA", "SERIE_A",
        "LIGUE_1", "MLS", "NWSL", "LIGA_MX", "BRASILEIRAO", "FIFA_WC",
        "COPA_AMERICA",
    },
    "golf": {"PGA", "LPGA", "LIV"},
    "tennis": {"ATP", "WTA"},
    "mma": {"UFC", "MMA"},
    "boxing": {"BOXING"},
    "cricket": {"IPL", "ICC"},
    "rugby": {"NRL", "SIX_NATIONS", "RUGBY"},
    "aussierules": {"AFL"},
    "esports": {"LOL", "CSGO", "DOTA", "VALORANT"},
}


def is_valid_sport_league_pair(sport_category: str | None, league: str | None) -> bool:
    """Return False for impossible sport/category league combinations.

    Missing league data stays valid because many game markets do not have
    llm_league set. Unknown sport categories also stay permissive so this guard
    only removes combinations we can confidently identify as misclassified.
    """
    if not sport_category or not league:
        return True
    valid_leagues = SPORT_CATEGORY_VALID_LEAGUES.get(sport_category.lower())
    if valid_leagues is None:
        return True
    return league.upper().strip() in valid_leagues


def is_power_4_team(team_name: str) -> bool:
    """Check if a team name matches a Power 4 school.

    Uses case-insensitive token-boundary matching to handle team name variations
    like "Alabama Crimson Tide" matching "Alabama", or "Ohio State Buckeyes" /
    "Ohio St Buckeyes" matching "Ohio State", while avoiding ambiguous non-Power 4 names.
    """
    if not team_name:
        return False
    name_norm = re.sub(r"\s+", " ", re.sub(r"[-–—]+", " ", team_name.lower())).strip()
    if _AMBIGUOUS_NON_POWER_4_RE.search(name_norm):
        return False
    name_expanded = re.sub(r"(?<![a-z0-9])st\.?(?![a-z0-9])", "state", name_norm)
    if _AMBIGUOUS_NON_POWER_4_RE.search(name_expanded):
        return False
    for p4_name in _POWER_4_LOWER:
        # Token-boundary matching handles "Alabama Crimson Tide" without
        # letting short names like "Cal" match unrelated words.
        if re.search(rf"(?<![a-z0-9]){re.escape(p4_name)}(?![a-z0-9])", name_expanded):
            return True
    for alias in _POWER_4_ALIASES:
        if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", name_expanded):
            return True
    return False

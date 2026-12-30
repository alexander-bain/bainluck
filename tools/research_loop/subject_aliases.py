"""Canonical alias patterns shared by title extraction and subject identity."""

from __future__ import annotations

import re

# Canonical entity / team alias table addressing Call 462 alias diversity defect.
ALIAS_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:u\.s\.a\.|u\.s\.|united states of america|united states)\b", re.I), "united_states"),
    (re.compile(r"\b(?:u\.k\.|united kingdom|great britain)\b", re.I), "united_kingdom"),
    (re.compile(r"\b(?:nyc|new york city)\b", re.I), "new_york_city"),
    (re.compile(r"\b(?:sf|san francisco)\b", re.I), "san_francisco"),
    (re.compile(r"\b(?:la lakers|los angeles lakers)\b", re.I), "los_angeles_lakers"),
    (re.compile(r"\b(?:la clippers|los angeles clippers)\b", re.I), "los_angeles_clippers"),
    (re.compile(r"\b(?:la dodgers|los angeles dodgers)\b", re.I), "los_angeles_dodgers"),
    (re.compile(r"\b(?:la rams|los angeles rams)\b", re.I), "los_angeles_rams"),
    (re.compile(r"\b(?:la chargers|los angeles chargers)\b", re.I), "los_angeles_chargers"),
    (re.compile(r"\b(?:okc|oklahoma city thunder|oklahoma city)\b", re.I), "oklahoma_city_thunder"),
    (re.compile(r"\b(?:buffalo bills|bills)\b", re.I), "buffalo_bills"),
    (re.compile(r"\b(?:kansas city chiefs|chiefs)\b", re.I), "kansas_city_chiefs"),
    (re.compile(r"\b(?:san francisco 49ers|49ers|niners)\b", re.I), "san_francisco_49ers"),
    (re.compile(r"\b(?:philadelphia eagles|eagles)\b", re.I), "philadelphia_eagles"),
    (re.compile(r"\b(?:new england patriots|patriots|pats)\b", re.I), "new_england_patriots"),
    (re.compile(r"\b(?:dallas cowboys|cowboys)\b", re.I), "dallas_cowboys"),
    (re.compile(r"\b(?:boston celtics|celtics)\b", re.I), "boston_celtics"),
    (re.compile(r"\b(?:golden state warriors|warriors)\b", re.I), "golden_state_warriors"),
    (re.compile(r"\b(?:ny knicks|new york knicks|knicks)\b", re.I), "new_york_knicks"),
    (re.compile(r"\b(?:ny yankees|new york yankees|yankees)\b", re.I), "new_york_yankees"),
    (re.compile(r"\b(?:man utd|manchester united|man united)\b", re.I), "manchester_united"),
    (re.compile(r"\b(?:man city|manchester city)\b", re.I), "manchester_city"),
    (re.compile(r"\b(?:psg|paris saint germain|paris saint-germain|paris sg)\b", re.I), "paris_saint_germain"),
    (re.compile(r"\b(?:barca|barcelona|fc barcelona)\b", re.I), "fc_barcelona"),
    (re.compile(r"\b(?:real madrid|los blancos)\b", re.I), "real_madrid"),
    (re.compile(r"\b(?:spurs|tottenham hotspur|tottenham)\b", re.I), "tottenham_hotspur"),
    (re.compile(r"\b(?:san antonio spurs)\b", re.I), "san_antonio_spurs"),
    (re.compile(r"\b(?:federal reserve|the fed)\b", re.I), "federal_reserve"),
    (re.compile(r"\b(?:donald trump|trump)\b", re.I), "donald_trump"),
    (re.compile(r"\b(?:elon musk|musk)\b", re.I), "elon_musk"),
    (re.compile(r"\b(?:taylor swift|swift)\b", re.I), "taylor_swift"),
    (re.compile(r"\b(?:gavin newsom|newsom)\b", re.I), "gavin_newsom"),
    (re.compile(r"\b(?:jd vance|j\.d\. vance|vance)\b", re.I), "jd_vance"),
    (re.compile(r"\b(?:philly|philadelphia)\b", re.I), "philadelphia"),
    (re.compile(r"\b(?:dc|d\.c\.|washington dc|washington d\.c\.)\b", re.I), "washington_dc"),
    (re.compile(r"\b(?:ai|artificial intelligence)\b", re.I), "artificial_intelligence"),
    (re.compile(r"\b(?:gdp|gross domestic product)\b", re.I), "gdp"),
    (re.compile(r"\b(?:cpi|consumer price index)\b", re.I), "cpi"),
    (re.compile(r"\b(?:nfl)\b", re.I), "nfl"),
    (re.compile(r"\b(?:nba)\b", re.I), "nba"),
    (re.compile(r"\b(?:mlb)\b", re.I), "mlb"),
    (re.compile(r"\b(?:nhl)\b", re.I), "nhl"),
)

# Title extraction searches in this order. A known primary needs a full match.
PATTERN_BY_ALIAS = {alias: pattern for pattern, alias in ALIAS_PATTERNS}

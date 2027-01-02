"""Discover image truth policy, verified entity art resolver, and monogram fallback (#12659).

Enforces Alex's Discover image rules across `/api/feed`, `/api/entertainment`, and
background image enrichment:

1. A **person**, **team**, **film**, or **song** (and named public companies /
   tickers) NEVER gets a stock photo (`images.pexels.com`).
2. Music / song / album / chart markets NEVER wear TMDB film backdrops
   (`image.tmdb.org`).
3. Known wrong, misleading, clip-art, or duplicate Pexels photo IDs audited on
   Discover are blocked on every market kind.
4. Where a verified real poster, album cover, headshot, or official team/nation
   crest is registered, serve that exact `https` URL with its `image_presentation`
   hint (`"portrait"`, `"logo"`, `"cover"`, `"photo"`).
5. Otherwise, clear any disallowed stock image to `None` and emit a deterministic
   `image_monogram` (`initials` on a rich subject colour) so no card renders a
   stock photo on a person/team/film/song or a blank mystery box.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import lru_cache, partial
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.utils.discover_cu_art_binding import (
    NOT_THE_COMPANY,
    ClubIndex,
    a_side_by_its_surname,
    asked_about,
    central_bank,
    club_logo_path,
    company_key,
    exchange_country,
    has_an_equal,
    is_a_pairing,
    is_about_a_seat_in_congress,
    is_about_a_team,
    is_about_washington,
    is_an_act_of_congress,
    is_only_a_name,
    is_the_other_side,
    joins_two_names,
    logo_fits,
    names_an_american_place,
    names_another_country,
    names_first,
    names_washington,
    option_country,
    read_contest,
    reads_as_a_full_name,
    the_work_ahead,
    title_country,
    without_countries,
    without_things_named_after,
)
from app.utils.music_image_guard import (
    is_music_market_ineligible_for_tmdb,
    sanitize_market_image_fields,
)
from app.utils.nation_flags import flag_url as nation_flag_url
from app.utils.nation_flags import is_nation

logger = logging.getLogger(__name__)

_REGISTER_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "discover"
    / "verified_discover_art.json"
)

# Pexels stock photos audited as wrong, misleading, clip-art, or duplicate on
# Discover's first 60 seats (#12659).
BLOCKED_PEXELS_PHOTO_IDS: frozenset[str] = frozenset(
    {
        "8919548",   # "2021 TO INVEST OR TO SELL?" Bitcoin coins on Fed & Rates
        "6289047",   # Toy red rocket on "PROFIT" flashcard (Kimi IPO)
        "6289061",   # Plastic toy bomb on $100 bill + "STOCKS" flashcard (Bloomberg IPO)
        "31825810",  # Shirtless rugby players holding sports cup (French election)
        "3970331",   # Johns Hopkins COVID-19 Global Cases dashboard (U.S. confirm aliens)
        "9321371",   # Brazilian Portuguese impeachment banner (U.S. House impeach Trump)
        "8728168",   # Sci-fi lab coat hologram (Jensen Huang divorce)
        "11460276",  # Taipei street rally (Jensen Huang Congress testimony)
        "12786869",  # "LOST CAT WOLF" utility-pole flyer (Most Searched People)
        "6326317",   # Unrelated man with megaphone (Jensen Huang Congress testimony)
        "32417524",  # Wooden blocks "2026" generic flatlay (AI bundle)
        "8850837",   # Duplicate "POLITICS" newspaper flatlay
        "8850633",   # Duplicate "POLITICS" newspaper flatlay
        "8044086",   # Stock vocal microphone on Song of the Year
        "18326060",  # Stock tuxedo silhouette on Next James Bond actor
        "41012782",  # #14624: refused stock photo on "Grand Slam Tennis" ("Who wins the Slam?")
        # #14080: each seen on a live card and looked at by eye.
        "5456824",   # "NO TO BULLYING" sign (Navier-Stokes)
        "15368254",  # Letter blocks "WHEN" (Riemann hypothesis)
        "32392499",  # Scattered letters "when" (a useful quantum computer)
        "4839383",   # "WHEN WILL IT END?" sign (Elder Scrolls VI)
        "8386430",   # Letter tiles "FUTURE" (Millennium Prize)
        "6929012",   # Office desk flatlay (Millennium Prize)
        "31594978",  # A display reading "H200" that is no graphics chip (H200 rental price)
        "32207822",  # Crane booms (B200 rental price)
        "3775132",   # An unknown woman with a guitar (Beyoncé's album)
        "4477285",   # Riot police in a city street (China blockades Taiwan)
        "12861275",  # A SpaceX booster, another company's rocket (Artemis III)
        "29123664",  # A map of the Middle East (next country on the Moon)
        "12955791",  # A foreign-exchange board (European Central Bank)
    }
)

_PEXELS_ID_RE = re.compile(r"/photos/(\d+)/")

# Rich, high-contrast deterministic subject colours for `initials on a colour`.
_MONOGRAM_PALETTE: tuple[tuple[str, str], ...] = (
    ("#1e3a8a", "#2563eb"),  # Royal cobalt
    ("#312e81", "#4f46e5"),  # Civic indigo
    ("#0f766e", "#14b8a6"),  # Editorial teal
    ("#7c2d12", "#ea580c"),  # Burnt sienna
    ("#581c87", "#9333ea"),  # Deep plum
    ("#831843", "#db2777"),  # Crimson rose
    ("#14532d", "#16a34a"),  # Forest emerald
    ("#7f1d1d", "#dc2626"),  # Arena crimson
    ("#1e293b", "#475569"),  # Cinema slate
    ("#78350f", "#d97706"),  # Warm amber
)

# Official ESPN CDN team & club logos (`https://a.espncdn.com/i/teamlogos/<league>/500/<code>.png`).
_ESPN_TEAM_LOGOS: dict[str, str] = {
    # NHL (32)
    "anaheim ducks": "nhl/500/ana",
    "boston bruins": "nhl/500/bos",
    "buffalo sabres": "nhl/500/buf",
    "calgary flames": "nhl/500/cgy",
    "carolina hurricanes": "nhl/500/car",
    "car hurricanes": "nhl/500/car",
    "chicago blackhawks": "nhl/500/chi",
    "colorado avalanche": "nhl/500/col",
    "columbus blue jackets": "nhl/500/cbj",
    "dallas stars": "nhl/500/dal",
    "detroit red wings": "nhl/500/det",
    "edmonton oilers": "nhl/500/edm",
    "edm oilers": "nhl/500/edm",
    "florida panthers": "nhl/500/fla",
    "los angeles kings": "nhl/500/la",
    "minnesota wild": "nhl/500/min",
    "min wild": "nhl/500/min",
    "montreal canadiens": "nhl/500/mtl",
    "nashville predators": "nhl/500/nsh",
    "new jersey devils": "nhl/500/nj",
    "nj devils": "nhl/500/nj",
    "new york islanders": "nhl/500/nyi",
    "new york rangers": "nhl/500/nyr",
    "ottawa senators": "nhl/500/ott",
    "philadelphia flyers": "nhl/500/phi",
    "pittsburgh penguins": "nhl/500/pit",
    "san jose sharks": "nhl/500/sj",
    "seattle kraken": "nhl/500/sea",
    "st louis blues": "nhl/500/stl",
    "tampa bay lightning": "nhl/500/tb",
    "toronto maple leafs": "nhl/500/tor",
    "utah hockey club": "nhl/500/utah",
    "utah mammoth": "nhl/500/utah",
    "vancouver canucks": "nhl/500/van",
    "vegas golden knights": "nhl/500/vgk",
    "washington capitals": "nhl/500/wsh",
    "winnipeg jets": "nhl/500/wpg",
    # NFL (32 + short names)
    "arizona cardinals": "nfl/500/ari",
    "atlanta falcons": "nfl/500/atl",
    "baltimore ravens": "nfl/500/bal",
    "buffalo bills": "nfl/500/buf",
    "carolina panthers": "nfl/500/car",
    "chicago bears": "nfl/500/chi",
    "cincinnati bengals": "nfl/500/cin",
    "cleveland browns": "nfl/500/cle",
    "dallas cowboys": "nfl/500/dal",
    "denver broncos": "nfl/500/den",
    "broncos": "nfl/500/den",
    "detroit lions": "nfl/500/det",
    "green bay packers": "nfl/500/gb",
    "houston texans": "nfl/500/hou",
    "indianapolis colts": "nfl/500/ind",
    "jacksonville jaguars": "nfl/500/jax",
    "kansas city chiefs": "nfl/500/kc",
    "las vegas raiders": "nfl/500/lv",
    "los angeles chargers": "nfl/500/lac",
    "los angeles rams": "nfl/500/lar",
    "miami dolphins": "nfl/500/mia",
    "minnesota vikings": "nfl/500/min",
    "new england patriots": "nfl/500/ne",
    "new orleans saints": "nfl/500/no",
    "new york giants": "nfl/500/nyg",
    "new york jets": "nfl/500/nyj",
    "philadelphia eagles": "nfl/500/phi",
    "pittsburgh steelers": "nfl/500/pit",
    "san francisco 49ers": "nfl/500/sf",
    "49ers": "nfl/500/sf",
    "seattle seahawks": "nfl/500/sea",
    "tampa bay buccaneers": "nfl/500/tb",
    "tennessee titans": "nfl/500/ten",
    "washington commanders": "nfl/500/wsh",
    # NBA (30)
    "atlanta hawks": "nba/500/atl",
    "boston celtics": "nba/500/bos",
    "brooklyn nets": "nba/500/bkn",
    "charlotte hornets": "nba/500/cha",
    "chicago bulls": "nba/500/chi",
    "cleveland cavaliers": "nba/500/cle",
    "dallas mavericks": "nba/500/dal",
    "denver nuggets": "nba/500/den",
    "detroit pistons": "nba/500/det",
    "golden state warriors": "nba/500/gs",
    "houston rockets": "nba/500/hou",
    "indiana pacers": "nba/500/ind",
    "los angeles clippers": "nba/500/lac",
    "la clippers": "nba/500/lac",
    "los angeles lakers": "nba/500/lal",
    "memphis grizzlies": "nba/500/mem",
    "miami heat": "nba/500/mia",
    "milwaukee bucks": "nba/500/mil",
    "minnesota timberwolves": "nba/500/min",
    "new orleans pelicans": "nba/500/no",
    "new york knicks": "nba/500/ny",
    "oklahoma city thunder": "nba/500/okc",
    "orlando magic": "nba/500/orl",
    "philadelphia 76ers": "nba/500/phi",
    "phoenix suns": "nba/500/phx",
    "portland trail blazers": "nba/500/por",
    "sacramento kings": "nba/500/sac",
    "san antonio spurs": "nba/500/sa",
    "toronto raptors": "nba/500/tor",
    "utah jazz": "nba/500/utah",
    "washington wizards": "nba/500/wsh",
    # MLB (30)
    "arizona diamondbacks": "mlb/500/ari",
    "atlanta braves": "mlb/500/atl",
    "baltimore orioles": "mlb/500/bal",
    "boston red sox": "mlb/500/bos",
    "chicago cubs": "mlb/500/chc",
    "chicago white sox": "mlb/500/chw",
    "cincinnati reds": "mlb/500/cin",
    "cleveland guardians": "mlb/500/cle",
    "colorado rockies": "mlb/500/col",
    "detroit tigers": "mlb/500/det",
    "houston astros": "mlb/500/hou",
    "kansas city royals": "mlb/500/kc",
    "los angeles angels": "mlb/500/laa",
    "los angeles dodgers": "mlb/500/lad",
    "miami marlins": "mlb/500/mia",
    "milwaukee brewers": "mlb/500/mil",
    "minnesota twins": "mlb/500/min",
    "new york mets": "mlb/500/nym",
    "new york yankees": "mlb/500/nyy",
    "athletics": "mlb/500/oak",
    "oakland athletics": "mlb/500/oak",
    "philadelphia phillies": "mlb/500/phi",
    "pittsburgh pirates": "mlb/500/pit",
    "san diego padres": "mlb/500/sd",
    "san francisco giants": "mlb/500/sf",
    "seattle mariners": "mlb/500/sea",
    "st louis cardinals": "mlb/500/stl",
    "tampa bay rays": "mlb/500/tb",
    "texas rangers": "mlb/500/tex",
    "toronto blue jays": "mlb/500/tor",
    "washington nationals": "mlb/500/wsh",
    # NCAA / CFP / MAC / FCS schools
    "indiana": "ncaa/500/84",
    "indiana hoosiers": "ncaa/500/84",
    "ohio state": "ncaa/500/194",
    "ohio state buckeyes": "ncaa/500/194",
    "oregon": "ncaa/500/2483",
    "oregon ducks": "ncaa/500/2483",
    "texas": "ncaa/500/251",
    "texas longhorns": "ncaa/500/251",
    "georgia": "ncaa/500/61",
    "georgia bulldogs": "ncaa/500/61",
    "penn state": "ncaa/500/213",
    "notre dame": "ncaa/500/87",
    "alabama": "ncaa/500/333",
    "tennessee": "ncaa/500/2633",
    "clemson": "ncaa/500/228",
    "boise state": "ncaa/500/68",
    "smu": "ncaa/500/2567",
    "western michigan": "ncaa/500/2711",
    "western michigan broncos": "ncaa/500/2711",
    "toledo": "ncaa/500/2649",
    "toledo rockets": "ncaa/500/2649",
    "ohio": "ncaa/500/195",
    "ohio bobcats": "ncaa/500/195",
    "miami oh": "ncaa/500/193",
    "miami redhawks": "ncaa/500/193",
    "bowling green": "ncaa/500/189",
    "northern illinois": "ncaa/500/2459",
    "kent state": "ncaa/500/2309",
    "eastern kentucky": "ncaa/500/2198",
    "central michigan": "ncaa/500/2117",
    "eastern michigan": "ncaa/500/2199",
    "ball state": "ncaa/500/2050",
    "buffalo": "ncaa/500/2084",
    "buffalo bulls": "ncaa/500/2084",
    "akron": "ncaa/500/2006",
    # Liga Profesional Argentina & global clubs + unambiguous pro nicknames
    "aldosivi": "soccer/500/9739",
    "sarmiento": "soccer/500/10158",
    "velez sarsfield": "soccer/500/21",
    "river plate": "soccer/500/16",
    "boca juniors": "soccer/500/5",
    "racing club": "soccer/500/15",
    "independiente": "soccer/500/11",
    "san lorenzo": "soccer/500/18",
    "arsenal": "soccer/500/359",
    "liverpool": "soccer/500/364",
    "real madrid": "soccer/500/86",
    "barcelona": "soccer/500/83",
    "lakers": "nba/500/lal",
    "celtics": "nba/500/bos",
    "warriors": "nba/500/gs",
    "knicks": "nba/500/ny",
    "timberwolves": "nba/500/min",
    "mavericks": "nba/500/dal",
    "nuggets": "nba/500/den",
    "dodgers": "mlb/500/lad",
    "yankees": "mlb/500/nyy",
    "red sox": "mlb/500/bos",
    "phillies": "mlb/500/phi",
    "cowboys": "nfl/500/dal",
    "chiefs": "nfl/500/kc",
    "eagles": "nfl/500/phi",
    "patriots": "nfl/500/ne",
    "packers": "nfl/500/gb",
    "ravens": "nfl/500/bal",
    "steelers": "nfl/500/pit",
    "seahawks": "nfl/500/sea",
    "bruins": "nhl/500/bos",
    "maple leafs": "nhl/500/tor",
    "canadiens": "nhl/500/mtl",
    "blackhawks": "nhl/500/chi",
    "oilers": "nhl/500/edm",
}

#: The same clubs, each tied to its sport and league, for every card this module draws (#14080).
_CLUBS_BY_CONTEST = ClubIndex(_ESPN_TEAM_LOGOS)

_EXACT_ONLY_TEAM_ALIASES: frozenset[str] = frozenset(
    {
        "indiana",
        "oregon",
        "texas",
        "georgia",
        "alabama",
        "tennessee",
        "clemson",
        "toledo",
        "ohio",
        "buffalo",
        "akron",
        "barcelona",
        "liverpool",
        "eagles",
        "warriors",
        "chiefs",
        "ravens",
    }
)

_SORTED_SUBSTRING_TEAM_ALIASES: tuple[tuple[str, str], ...] = tuple(
    sorted(
        (
            (k, v)
            for k, v in _ESPN_TEAM_LOGOS.items()
            if len(k) >= 6 and k not in _EXACT_ONLY_TEAM_ALIASES
        ),
        key=lambda kv: len(kv[0]),
        reverse=True,
    )
)

_SPORTS_IMAGE_CATEGORIES: frozenset[str] = frozenset(
    {
        "sports",
        "football",
        "basketball",
        "baseball",
        "hockey",
        "soccer",
        "mma",
        "golf",
        "tennis",
        "nfl",
        "nba",
        "mlb",
        "nhl",
        "ncaaf",
        "ncaab",
        "ufc",
        "f1",
        "motorsport",
        "boxing",
        "cricket",
        "rugby",
    }
)
_DISCOVER_COUNTRY_ISO: dict[str, str] = {
    "israel": "il",
    "israeli": "il",
    "spain": "es",
    "spanish": "es",
    "france": "fr",
    "french": "fr",
    "germany": "de",
    "german": "de",
    "united kingdom": "gb",
    "british": "gb",
    "canada": "ca",
    "canadian": "ca",
    "japan": "jp",
    "japanese": "jp",
    "south korea": "kr",
    "south korean": "kr",
    "brazil": "br",
    "brazilian": "br",
    "mexico": "mx",
    "mexican": "mx",
    "argentina": "ar",
    "italy": "it",
    "italian": "it",
    "poland": "pl",
    "polish": "pl",
    "romania": "ro",
    "romanian": "ro",
    "australia": "au",
    "australian": "au",
    "new zealand": "nz",
    "india": "in",
    "indian": "in",
    "china": "cn",
    "chinese": "cn",
    "taiwan": "tw",
    "taiwanese": "tw",
    "ukraine": "ua",
    "ukrainian": "ua",
    "russia": "ru",
    "russian": "ru",
    "iran": "ir",
    "iranian": "ir",
    "turkey": "tr",
    "turkish": "tr",
    "ireland": "ie",
    "irish": "ie",
    "netherlands": "nl",
    "dutch": "nl",
    "portugal": "pt",
    "portuguese": "pt",
    "chile": "cl",
    "colombia": "co",
    "peru": "pe",
    "venezuela": "ve",
    "cuba": "cu",
    "philippines": "ph",
}

_VERIFIED_TMDB_MUSIC_AWARD_URLS: frozenset[str] = frozenset(
    {
        "https://image.tmdb.org/t/p/w780/11QwqK3hUCWkLJclPUPzd6tgtxL.jpg",
        "https://image.tmdb.org/t/p/w342/2itSpL4aBPoJXQ4QVtBFxQyz0j0.jpg",
    }
)

_DISCOVER_DOMAIN_FALLBACK_ALIASES: dict[str, str] = {
    "music": "domain-fallback-music",
    "entertainment": "domain-fallback-entertainment",
    "football": "domain-fallback-football",
    "basketball": "domain-fallback-basketball",
    "baseball": "domain-fallback-baseball",
    "hockey": "domain-fallback-hockey",
    "soccer": "domain-fallback-soccer",
    "golf": "domain-fallback-golf",
    "mma": "domain-fallback-mma",
    "economics": "domain-fallback-economics",
    "finance": "domain-fallback-economics",
    "business": "domain-fallback-economics",
    "tech": "domain-fallback-tech",
    "ai": "domain-fallback-tech",
    "science": "domain-fallback-tech",
    "esports": "domain-fallback-tech",
    "geopolitics": "domain-fallback-geopolitics",
    "world": "domain-fallback-geopolitics",
    "weather": "domain-fallback-weather",
    "climate": "domain-fallback-weather",
    "health": "domain-fallback-health",
    "politics": "domain-fallback-politics",
}

_MUSIC_TITLE_RE = re.compile(
    r"\b("
    r"grammys?|grammy\s+awards?|latin\s+grammys?|"
    r"song\s+of\s+the\s+year|record\s+of\s+the\s+year|album\s+of\s+the\s+year|"
    r"best\s+original\s+song|"
    r"best\s+[a-z\s]{0,30}\s+(?:album|song|music\s+performance|rap\s+performance|pop\s+solo\s+performance|vocal\s+album)|"
    r"billboard\s+(?:hot\s+100|200|#?\d+\s+(?:song|artist|album))|"
    r"(?:top|most)\s+(?:u\.?s\.?\s+|global\s+)?streamed\s+(?:song|artist|album)|"
    r"spotify\s+(?:#?\d+|top|most\s+streamed|global|u\.?s\.?|chart|daily|weekly|artist|song|album|streams)|"
    r"apple\s+music|"
    r"coachella|glastonbury|lollapalooza|rolling\s+loud|"
    r"perform\s+at\s+.+|weeks\s+at\s+no\.\s*1|"
    r"release\s+(?:a\s+)?new\s+(?:album|song|single|ep|mixtape)|"
    r"gta\s+vi:\s+the\s+album|featured\s+on\s+.*album|"
    r"eurovision|halftime\s+show\s+headliner"
    r")\b",
    re.IGNORECASE,
)
_FILM_TITLE_RE = re.compile(
    r"(?:"
    r"\b(?:oscars?|academy\s+awards?|golden\s+globes?|emmys?|bafta|cannes|tony\s+awards?|"
    r"best\s+(?:picture|director|actor|actress|supporting\s+actor|supporting\s+actress|casting|animated\s+feature|motion\s+picture|screenplay)|"
    r"rotten\s+tomatoes|box\s+office|opening\s+weekend|highest\s+grossing\s+movie|"
    r"top\s+(?:global\s+|u\.?s\.?\s+)?netflix\s+(?:movie|show|series)|"
    r"tv\s+shows?\s+cancelled|searched\s+(?:tv\s+show|movie|film)|"
    r"(?:the\s+)?game\s+awards|game\s+of\s+the\s+year|best\s+(?:audio\s+design|narrative|independent\s+game|game\s+direction|multiplayer)|"
    r"james\s+bond|next\s+007|marvel|star\s+wars|dc\s+studios|"
    r"the\s+batman|spider-man|superman|jumanji|toy\s+story|avengers|hunger\s+games)\b|"
    r"#\d+\s+(?:u\.?s\.?\s+|global\s+)?netflix\s+(?:movie|show|series)\b|"
    r"#1\s+movie\s+on\s+netflix\b"
    r")",
    re.IGNORECASE,
)
_REALITY_COMPETITION_RE = re.compile(
    r"\b("
    r"dancing\s+with\s+the\s+stars|survivor|big\s+brother|love\s+island|"
    r"bachelorette|the\s+bachelor|the\s+traitors|american\s+idol|the\s+voice|rupaul"
    r")\b",
    re.IGNORECASE,
)
_PERSON_FILM_AWARD_OR_CAST_RE = re.compile(
    r"\b(director|actor|actress|cast|moneypenny|felix\s+leiter|host)\b",
    re.IGNORECASE,
)
_TEAM_SPORT_CATS: frozenset[str] = frozenset(
    {
        "basketball",
        "football",
        "baseball",
        "hockey",
        "soccer",
        "rugby",
        "cricket",
    }
)
_TEAM_TITLE_RE = re.compile(
    r"\b("
    r"super\s+bowl\s+(?:winner|champion|matchup)|"
    r"stanley\s+cup|world\s+series|nba\s+finals|nba\s+champion|"
    r"world\s+cup\s+(?:winner|champion)|champions\s+league|"
    r"playoffs?|division\s+(?:winner|front-runners)|relegated|relegation|"
    r"college\s+football\s+playoff"
    r")\b",
    re.IGNORECASE,
)
_TICKER_RE = re.compile(r"\(([A-Z]{2,5})\)")
_ORG_TITLE_RE = re.compile(
    r"\b("
    r"ipo|quarterly\s+earnings|beat\s+earnings|market\s+cap|"
    r"kimi|moonshot\s+ai|bloomberg|openai|anthropic|spacex|stripe|databricks|spotify"
    r")\b",
    re.IGNORECASE,
)
_PARTY_OR_BUCKET_OUTCOME_RE = re.compile(
    r"^("
    r"yes|no|not\s+.+|none|other(?:\s*\(.*\))?|no\s+change|no\s+head\s+of\s+state|"
    r"before\s+.+|after\s+.+|by\s+.+|at\s+least\s+.+|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}.*|"
    r"above\s+.+|below\s+.+|top\s+\d+|"
    r"\d+(?:st|nd|rd|th)(?:\s*[-–]\s*\d+(?:st|nd|rd|th))?|"
    r"[\$<>≤≥\-+\d\.%\s]+(?:\s*(?:bps|m|b|k|\+|-.*))?|"
    r".*\((?!(?:FL|OH|NY)\))[A-Z]{2,5}\)$"  # a ticker, not "Miami (FL)"
    r")$",
    re.IGNORECASE,
)
_PERSON_TOKEN = r"(?:de|der|le|la|van|von|di|del|da|[IVXLCDM]{1,6}|Jr\.|Sr\.|[A-ZÀ-ÖØ-ÞĀ-Ž](?:[^\W\d_]|[.\-'’])*)"
_IMPEACH_NAMES = r"Trump|Biden|Macron|Lula|Yoon"
_LEADER_NAMES = r"Trump|Putin|Netanyahu|Zelenskyy?|Xi\s+Jinping|Modi"
#: "Will Trump tariffs be refunded?" is about the tariffs.
_WHAT_IS_THEIRS = (
    r"and|or|vs|tariffs?|officials?|voters?|supporters?|family|cabinet|administration|nominees?|picks?\s+be|allies|ally|"
    r"appointees?|lawyers?|loyalists?|era|policy|policies|rallies|rally|judges?|accounts?|bibles?|sneakers?|coin|memecoin"
)
_KNOWN_LEADER = re.compile(rf"\b(?:{_IMPEACH_NAMES}|{_LEADER_NAMES})\b", re.IGNORECASE)
_PERSON_HEADLINE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        rf"^Will\s+([A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ](?:[^\W\d_]|[\-'’])*(?:\s+{_PERSON_TOKEN}){{1,4}}?(?:,\s+(?i:jr|sr|ii|iii|iv|junior|senior)\.?)?)\s+"
        r"(?i:join|attend|testify|publicly\s+testify|resign|step\s+down|win|beat|divorce|leave|endorse|pardon|visit|meet|release|announce|confirm|perform|host|star\s+in|be\s+(?:time\s+person|named|cast|elected|appointed|impeached|arrested))\b"
    ),
    re.compile(
        r"^Will\s+(Drake|Rihanna|Adele|Beyonc[eé]|Eminem|Madonna|Shakira|Rosal[ií]a|SZA|Usher|Cher|Bono|Future)\s+"
        r"(?i:release|perform|headline|win|tour|drop|attend|announce)\b"
    ),
    re.compile(
        # "Will Trump announce" asks about Trump. "Will Smith announces" is about Will Smith.
        rf"^(?!Will\s+\S+\s+announce\b)([A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+(?:\s+{_PERSON_TOKEN}){{1,3}}?(?:,\s+(?i:jr|sr|ii|iii|iv|junior|senior)\.?)?)\s+"
        r"(?i:out\s+as|divorce|announces?|impeached|pardoned|arrested|confirmed\s+as)\b"
    ),
    re.compile(
        rf"^([A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+(?:\s+{_PERSON_TOKEN}){{1,2}}?(?:,\s+(?i:jr|sr|ii|iii|iv|junior|senior)\.?)?)\s+and\s+[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+(?:\s+{_PERSON_TOKEN}){{1,2}}?(?:,\s+(?i:jr|sr|ii|iii|iv|junior|senior)\.?)?\s+"
        r"(?i:engaged|married|confirm\s+relationship|break\s+up|divorce|dating)\b"
    ),
    re.compile(
        rf"^([A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+(?:\s+{_PERSON_TOKEN}){{1,2}}?(?:,\s+(?i:jr|sr|ii|iii|iv|junior|senior)\.?)?)\s+as\s+[A-Z][A-Za-z0-9\s\-']+\??$"
    ),
    re.compile(
        rf"^([A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+(?:\s+{_PERSON_TOKEN}){{1,2}}?(?:,\s+(?i:jr|sr|ii|iii|iv|junior|senior)\.?)?)(?::\s+.+\b(?i:sale\s+price)\b|['’]s\s+[“\"].+[”\"]\s+(?i:sale\s+price)\b|\s+baby:)"
    ),
    re.compile(rf"\bimpeach\s+({_IMPEACH_NAMES})\b", re.IGNORECASE),
    re.compile(rf"\bWill\s+({_LEADER_NAMES})\s+be\b", re.IGNORECASE),
    # "Will Trump pardon a turkey?": one surname and a verb. "Trump and Putin" are two people.
    re.compile(
        rf"^(?!.*\b(?:[Ww]ho|[Ww]hom|[Ww]hich|[Ww]here)\b).*\b[Ww]ill\s+({_LEADER_NAMES})\s+(?!(?:{_WHAT_IS_THEIRS})\b)[a-z]"
    ),
    re.compile(r"^(?:Will\s+)?(Trump)['’]s\s+(?i:name|approval|net\s+worth|signature)\b"),
    re.compile(
        r"^(Trump)\s+(?i:approval|net\s+worth|impeached|removed|resigns?|out|re-?elected|pardons?|says|wins?|leaves?|visits?|"
        r"announces?|signs?|ends?|declares?|agrees?|renames?|fires?|nominates?|vetoes|endorses?|invokes?|meets?|imposes?|"
        r"attends?|sues?|bans?|raises?|cuts?)\b"
    ),
)
_PERSON_ELECTION_OR_ROLE_RE = re.compile(
    r"\b("
    r"presidential\s+election|governor\s+election|mayor\s+election|"
    r"prime\s+minister|minister\s+of\s+finance|leader\s+end\s+of|"
    r"next\s+ceo\s+of|most\s+searched\s+people|year\s+in\s+search.*#1\s+search|"
    r"time\s+person\s+of\s+the\s+year|nobel\s+peace\s+prize|guests\s+this\s+year|"
    r"ufc\s+.*champion|mvp\s+winner"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VisualSubject:
    kind: str  # "person" | "team" | "film" | "song" | "organization" | "topic"
    label: str
    initials: str
    bg_hex: str
    accent_hex: str


@lru_cache(maxsize=4096)
def _fold_ascii(value: str | None) -> str:
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9\s]", " ", ascii_only.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


_REGISTER_CACHE: list[dict[str, dict[str, str]]] = []


def _url_host_matches(url: str | None, *domains: str) -> bool:
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    if not host:
        return False
    return any(host == d or host.endswith(f".{d}") for d in domains)


_ARCHIVE_MBID_THUMB_RE = re.compile(
    r"^/\d+/items/mbid-([0-9a-f-]+)/mbid-[0-9a-f-]+-(\d+)_thumb(250|500|1200)\.jpg$",
    re.IGNORECASE,
)
_ARCHIVE_ITEMS_RE = re.compile(r"^/\d+/items/([^/]+/.+)$")


def normalize_archive_image_url(url: str | None) -> str | None:
    """Rewrite Internet Archive storage-node URLs (`dn7*.ca.archive.org`, `ia*.us.archive.org`)
    to stable Cover Art Archive or `archive.org/download/...` addresses (#12659).
    """
    if not url:
        return url
    raw = url.strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host.endswith(".archive.org") and host != "archive.org":
        mbid_match = _ARCHIVE_MBID_THUMB_RE.match(parsed.path or "")
        if mbid_match:
            mbid, imgid, size = mbid_match.group(1), mbid_match.group(2), mbid_match.group(3)
            return f"https://coverartarchive.org/release/{mbid}/{imgid}-{size}.jpg"
        item_match = _ARCHIVE_ITEMS_RE.match(parsed.path or "")
        if item_match:
            return f"https://archive.org/download/{item_match.group(1)}"
    return raw


def _load_verified_register() -> dict[str, dict[str, str]]:
    if _REGISTER_CACHE:
        return _REGISTER_CACHE[0]
    index: dict[str, dict[str, str]] = {}
    try:
        doc = json.loads(_REGISTER_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("verified_discover_art.json unreadable: %s", exc)
        _REGISTER_CACHE.append(index)
        return index

    allowed = set(doc.get("allowed_hosts") or [])
    for entry in doc.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        verified = str(entry.get("verified_subject") or "").strip()
        if not url or not verified or is_stock_photo_url(url):
            continue
        parsed = urlparse(url)
        if parsed.scheme != "https" or (parsed.hostname or "") not in allowed:
            logger.warning("Refusing unverified host in discover art register: %s", url)
            continue
        record = {
            "url": url,
            "kind": str(entry.get("kind") or "person"),
            "presentation": str(entry.get("presentation") or "photo"),
            "credit": str(entry.get("credit") or ""),
            "author": str(entry.get("author") or ""),
            "license": str(entry.get("license") or ""),
            "source_page": str(entry.get("source_page") or ""),
            "verified_subject": verified,
        }
        if entry.get("player_sport"):
            record["player_sport"] = str(entry["player_sport"])
        for alias in entry.get("aliases") or []:
            norm = _fold_ascii(str(alias))
            if norm and norm not in index:
                index[norm] = record
        if record["kind"] == "person":
            # Reverse lookup for an already illustrated card re-entering the feed.
            index[f"portrait:{url}"] = record
        # Its own name too, for `_SUBJECT_BACKDROPS`. The colon keeps it out of every title
        # match: a folded title has none.
        index[f"key:{entry.get('entity_key')}"] = record
    _REGISTER_CACHE.append(index)
    return index


def is_pexels_url(url: str | None) -> bool:
    return _url_host_matches(url, "pexels.com")


def is_stock_photo_url(url: str | None) -> bool:
    return _url_host_matches(url, "pexels.com", "unsplash.com", "pixabay.com", "istockphoto.com", "shutterstock.com")


def is_tmdb_url(url: str | None) -> bool:
    return _url_host_matches(url, "tmdb.org")


def is_blocked_pexels_photo(url: str | None) -> bool:
    if not url or not is_pexels_url(url):
        return False
    match = _PEXELS_ID_RE.search(url)
    if not match:
        return False
    return match.group(1) in BLOCKED_PEXELS_PHOTO_IDS


def filter_refused_image_url(url: str | None) -> str | None:
    """Return None when ``url`` is an empty string or a refused stock photo (#14624)."""
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or is_blocked_pexels_photo(cleaned):
        return None
    return cleaned


def _palette_for(label: str, kind: str) -> tuple[str, str]:
    if kind == "film":
        return ("#1e293b", "#475569")
    if kind == "song":
        return ("#581c87", "#9333ea")
    digest = hashlib.sha256(_fold_ascii(label or kind).encode("utf-8")).digest()
    return _MONOGRAM_PALETTE[digest[0] % len(_MONOGRAM_PALETTE)]


_INITIALS_NOISE_WORDS: frozenset[str] = frozenset(
    {
        "the", "of", "and", "or", "in", "on", "at", "to", "for", "from", "with",
        "will", "who", "what", "when", "where", "which", "how", "high", "low",
        "be", "is", "are", "does", "do", "a", "an", "by", "before", "after",
        "end", "during", "through", "next", "new", "announced", "announce",
        "win", "wins", "winner", "champion", "championship", "election",
        "ipo", "closing", "market", "cap", "quarterly", "earnings", "beat",
        "close", "above", "below", "go", "reach", "hit",
        "rotten", "tomatoes", "score", "opening", "weekend", "domestic", "box", "office",
        "inc", "corp", "corporation", "ltd", "llc", "plc", "holdings", "group",
    }
)


def compute_initials(label: str | None, *, ticker_ok: bool = True) -> str:
    raw = (label or "").strip()
    if not raw:
        return "BL"
    if ticker_ok:
        ticker_match = _TICKER_RE.search(raw)
        if ticker_match:
            return ticker_match.group(1)[:5].upper()
    # Special case: "Kimi (Moonshot AI)" -> "KM"
    if re.search(r"\bkimi\b.*\bmoonshot\b", raw, re.IGNORECASE):
        return "KM"
    # Strip trailing artist separator for song titles ("Choosin' Texas - Ella Langley")
    if " - " in raw:
        raw = raw.split(" - ", 1)[0].strip()
    if ": " in raw and raw.lower().startswith(("afc ", "nfc ", "al ", "nl ")):
        raw = raw.split(": ", 1)[1].strip()
    # Remove parenthetical qualifiers so "(Men's)" or "(2026)" never becomes the last initial
    raw_no_parens = re.sub(r"\([^)]*\)", " ", raw).strip() or raw

    raw_tokens = [
        re.sub(r"[^A-Za-z0-9À-ÖØ-öø-ÿ]", "", w)
        for w in raw_no_parens.split()
    ]
    raw_tokens = [w for w in raw_tokens if w]
    filtered = [
        w
        for w in raw_tokens
        if w.lower() not in _INITIALS_NOISE_WORDS
        and not re.fullmatch(r"(?:\d+|q[1-4]|\d+(?:st|nd|rd|th))", w.lower())
    ]
    words = filtered or [
        w for w in raw_tokens if not re.fullmatch(r"\d+", w)
    ] or raw_tokens
    if not words:
        return "BL"
    if len(words) == 1:
        word = words[0].upper()
        return word[:3] if len(word) <= 3 and word.isalpha() else word[:2]
    second_idx = -1 if len(words) <= 3 else 1
    return (words[0][0] + words[second_idx][0]).upper()


def _first_meaningful_outcome_name(top_outcomes: list[dict[str, Any]] | None) -> str | None:
    """The leader's name, or None when the leader is no name of its own ("Other", "Yes", "Above 5")."""
    for out in (top_outcomes or [])[:1]:
        if not isinstance(out, dict):
            continue
        name = str(out.get("name") or out.get("label") or "").strip()
        if not name:
            continue
        if _PARTY_OR_BUCKET_OUTCOME_RE.match(name):
            continue
        return name
    return None


def _looks_like_person_name(text: str | None) -> bool:
    if not text:
        return False
    tokens = [t for t in text.strip().split() if t]
    if not (2 <= len(tokens) <= 4):
        return False
    bad_words = {
        "party", "congress", "united", "states", "republic", "city", "county",
        "team", "club", "hurricanes", "dodgers", "49ers", "yankees", "brewers",
        "celtics", "wild", "oilers", "devils", "avalanche", "apple", "nvidia",
        "alphabet", "microsoft", "amazon", "tesla", "google", "meta", "above",
        "below", "before", "after", "top", "no", "yes", "the", "season", "episode",
        "movie", "film", "show", "night", "with", "incumbent",
    }
    lower_tokens = {re.sub(r"[^a-z]", "", t.lower()) for t in tokens}
    if lower_tokens & bad_words:
        return False
    return all(t[0].isupper() for t in tokens if t[0].isalpha())


_PERSON_SUFFIX = re.compile(r"\b(?:jr|sr|ii|iii|iv|junior|senior)\b", re.IGNORECASE)
_QUESTION_NAME = re.compile(
    rf"^Will\s+({_PERSON_TOKEN}(?:\s+{_PERSON_TOKEN}){{1,5}}"
    rf"(?:,?\s+(?i:{_PERSON_SUFFIX.pattern})\.?(?:['’]s)?)?)(?=\s+[a-z]|\?)"
)


def _question_named_subject(title: str) -> tuple[str, str] | None:
    """Protect a registered name even when the verb has no headline template."""
    match = _QUESTION_NAME.match(title)
    if not match:
        return None
    label = match[1]
    registry = _load_verified_register()
    folded = _fold_ascii(label)
    # Strip only the final possessive in "De'Anna May Jr.’s next film".
    # A business may have the possessive in its registered name.
    if label.endswith(("'s", "’s")):
        if entry := registry.get(folded):
            return entry["kind"], label
        label = label[:-2]
        folded = _fold_ascii(label)
    # A title can be about a company or a work, even if its name contains
    # a person's full name. Preserve exact non-person matches.
    if entry := registry.get(folded):
        return ("person", label) if entry["kind"] == "person" else None
    # "Morgan Jamie Hale" cannot borrow the picture of "Jamie Hale".
    # Check whole words and skip single surnames and reverse lookup keys.
    padded = f" {folded} "
    for alias, entry in registry.items():
        if " " in alias and entry["kind"] == "person" and f" {alias} " in padded:
            return "person", label
    return None


def classify_market_visual_subject(
    name: str | None,
    category: str | None = None,
    top_outcomes: list[dict[str, Any]] | None = None,
) -> VisualSubject:
    title = (name or "").strip()
    cat = (category or "").strip().lower()
    lead_outcome = _first_meaningful_outcome_name(top_outcomes)

    # 1. Explicit person in headline (e.g., "Will Justin Bieber attend Super Bowl LXI?",
    #    "Will Drake release a new album?", "Kim Kardashian announces...", "Mark Ruffalo as Hulk?",
    #    "Matthew Wong: Untitled (2017; lot 5A) sale price?")
    for pat in _PERSON_HEADLINE_PATTERNS:
        m = pat.search(title)
        if m:
            person_raw = m.group(1).strip()
            if person_raw.lower() == "trump":
                person_raw = "Donald Trump"
            elif person_raw.lower() == "putin":
                person_raw = "Vladimir Putin"
            bg, acc = _palette_for(person_raw, "person")
            return VisualSubject("person", person_raw, compute_initials(person_raw, ticker_ok=False), bg, acc)

    # Count questions put the name in front of a noun rather than a verb.
    if title.lower().startswith("how many "):
        match = _NAME_SPAN.match(title, len("how many "))
        if match and _possible_name(match[0], tail=title[match.end():]):
            label = match[0].removesuffix("'s").removesuffix("’s")
            bg, acc = _palette_for(label, "person")
            return VisualSubject("person", label, compute_initials(label, ticker_ok=False), bg, acc)

    # A name in the question outranks the leading outcome.
    if named := _question_named_subject(title):
        kind, label = named
        bg, acc = _palette_for(label, kind)
        return VisualSubject(kind, label, compute_initials(label, ticker_ok=False), bg, acc)

    # 2. Song / music / album / chart / music festival
    if _MUSIC_TITLE_RE.search(title):
        subj = lead_outcome or title
        bg, acc = _palette_for(subj, "song")
        return VisualSubject("song", subj, compute_initials(subj, ticker_ok=False), bg, acc)

    # 3. Reality competition shows (person leader -> person; show-level -> film)
    if _REALITY_COMPETITION_RE.search(title):
        if lead_outcome and _looks_like_person_name(lead_outcome):
            bg, acc = _palette_for(lead_outcome, "person")
            return VisualSubject("person", lead_outcome, compute_initials(lead_outcome, ticker_ok=False), bg, acc)
        bg, acc = _palette_for(title, "film")
        return VisualSubject("film", title, compute_initials(title, ticker_ok=False), bg, acc)

    # 4. Film / TV / Screen & Game awards (person categories & casting resolve on the person leader)
    if _FILM_TITLE_RE.search(title) or (cat == "entertainment" and '"' in title):
        if lead_outcome and _looks_like_person_name(lead_outcome) and _PERSON_FILM_AWARD_OR_CAST_RE.search(title):
            bg, acc = _palette_for(lead_outcome, "person")
            return VisualSubject("person", lead_outcome, compute_initials(lead_outcome, ticker_ok=False), bg, acc)
        quoted = re.search(r'["“]([^"”]{2,80})["”]', title)
        subj = quoted.group(1).strip() if quoted else (lead_outcome or title)
        bg, acc = _palette_for(subj, "film")
        return VisualSubject("film", subj, compute_initials(subj, ticker_ok=False), bg, acc)

    # 5. Sports team / club / nation championship or playoff
    if cat == "mma" or "ufc" in title.lower():
        subj = lead_outcome or title
        bg, acc = _palette_for(subj, "person")
        return VisualSubject("person", subj, compute_initials(subj, ticker_ok=False), bg, acc)

    if cat in _TEAM_SPORT_CATS or _TEAM_TITLE_RE.search(title):
        subj = lead_outcome or title
        # "Georgia vs Texas", "Georgia beats Texas": the side named first.
        subj = re.split(r"\s+(?:vs\.?|beats?|defeats?)\s+", subj, maxsplit=1, flags=re.IGNORECASE)[0].strip()
        bg, acc = _palette_for(subj, "team")
        return VisualSubject("team", subj, compute_initials(subj, ticker_ok=False), bg, acc)

    # 6. Candidate / leader / CEO / Most Searched / TIME Person of the Year markets whose leader is a person
    if _PERSON_ELECTION_OR_ROLE_RE.search(title) and lead_outcome and _looks_like_person_name(lead_outcome):
        bg, acc = _palette_for(lead_outcome, "person")
        return VisualSubject("person", lead_outcome, compute_initials(lead_outcome, ticker_ok=False), bg, acc)

    # 7. Named company / ticker / IPO / platform
    ticker_m = _TICKER_RE.search(title)
    if ticker_m or _ORG_TITLE_RE.search(title):
        if "spotify" in title.lower():
            subj = "Spotify"
        else:
            comp_m = re.search(
                r"(?:Will|How\s+high\s+will)\s+([A-Z][A-Za-z0-9\s\.\(\)&\-]{1,40}?\([A-Z]{2,5}\)|Kimi\s*\(Moonshot\s*AI\)|Bloomberg)",
                title,
            )
            subj = comp_m.group(1).strip() if comp_m else title
        bg, acc = _palette_for(subj, "organization")
        return VisualSubject("organization", subj, compute_initials(subj, ticker_ok=True), bg, acc)

    # 8. General macro / weather / geopolitics / infrastructure topic
    bg, acc = _palette_for(title or cat or "Discover", "topic")
    return VisualSubject("topic", title or "Discover", compute_initials(title, ticker_ok=False), bg, acc)


def _lookup_team_or_nation_logo(candidate: str | None) -> str | None:
    if not candidate:
        return None
    raw = candidate.strip()
    if " vs " in raw.lower():
        raw = re.split(r"\s+vs\.?\s+", raw, maxsplit=1, flags=re.IGNORECASE)[0].strip()
    if ": " in raw and raw.lower().startswith(("afc ", "nfc ", "al ", "nl ")):
        raw = raw.split(": ", 1)[1].strip()
    norm = _fold_ascii(raw)
    if norm in _ESPN_TEAM_LOGOS:
        return f"https://a.espncdn.com/i/teamlogos/{_ESPN_TEAM_LOGOS[norm]}.png"
    flag = nation_flag_url(raw, size="w320")
    if flag:
        return flag
    padded = f" {norm} "
    best_match: tuple[int, int, str] | None = None
    for alias, path in _SORTED_SUBSTRING_TEAM_ALIASES:
        pos = padded.find(f" {alias} ")
        if pos >= 0:
            cand = (pos, -len(alias), path)
            if best_match is None or cand < best_match:
                best_match = cand
    if best_match is not None:
        return f"https://a.espncdn.com/i/teamlogos/{best_match[2]}.png"
    return None


def _entry_to_resolved_dict(verified: dict[str, str]) -> dict[str, Any]:
    url = normalize_archive_image_url(verified["url"]) or verified["url"]
    return {
        "image_url": url,
        "image_width": None,
        "image_height": None,
        "image_presentation": verified["presentation"],
        "image_monogram": None,
        **({"image_credit": verified["credit"]} if verified.get("credit") else {}),
        **({"image_author": verified["author"]} if verified.get("author") else {}),
        **({"image_license": verified["license"]} if verified.get("license") else {}),
        **({"image_source_page": verified["source_page"]} if verified.get("source_page") else {}),
    }


#: Storm of the X-Men is no storm, and "Alien: Earth" is no alien.
_SCREEN_SECTIONS = frozenset({"entertainment", "culture", "pop culture"})
_AWARDS_CEREMONY_RE = re.compile(
    r"\b(grammys?|grammy\s+awards?|latin\s+grammys?|oscars?|academy\s+awards?|emmys?|golden\s+globes?)\b",
    re.IGNORECASE,
)
_WEATHER_KEYWORD_RE = re.compile(
    r"\b(rain|rainfall|snow|snowfall|temperature|hurricane|tornado|storm|earthquake|wildfire|flood|drought|celsius|fahrenheit|"
    r"heat\s+(?:wave|index)|heatwave|(?:super)?volcan\w+|eruptions?)\b",
    re.IGNORECASE,
)
_POLITICS_KEYWORD_RE = re.compile(
    r"\b(election|senate|congress|house\s+of\s+representatives|parliament|governor|mayor|white\s+house|impeach|supreme\s+court|cabinet|confirm(?:ed)?\s+as)\b",
    re.IGNORECASE,
)
_ECONOMICS_KEYWORD_RE = re.compile(
    r"\b(ipo|inflation|cpi|gdp|recession|tariffs?|interest\s+rate|fed\s+rate|fomc|treasury|unemployment|crude\s+oil)\b",
    re.IGNORECASE,
)
_GEOPOLITICS_KEYWORD_RE = re.compile(
    r"\b(strait|canal|ceasefire|nato|sanctions?|treaty|airspace|blockade|territorial)\b",
    re.IGNORECASE,
)
_TECH_KEYWORD_RE = re.compile(
    r"\b(openai|anthropic|claude|gemini|chatgpt|gpt-\d|semiconductor|data\s+center|valve|steam|gta\s+vi|playstation|nintendo)\b",
    re.IGNORECASE,
)

_EARTH = "batch7-extreme-earth-2026"
#: The section's general picture gives way to one that shows the market's subject
#: (#14080). By section alone, a Mars landing had a server rack, snow in
#: Philadelphia had lightning over Dallas, and a festival's headliners had the Oscar
#: statuette, which stands for an award and for nothing else. Per section, read in
#: order; each name is an `entity_key` of the verified register. A subject without a
#: fitting verified picture keeps its section's.
_SPACE = (
    r"mars|moon|lunar|artemis|starship|nasa|astronauts?|asteroids?|spacecraft|space\s+station|falcon\s+(?:9|heavy)|"
    r"spacex|rocket\s+lab|new\s+glenn|blue\s+origin"
)
_GAMES = (
    r"video\s+games?|valve|steam|playstation|nintendo|xbox|gta\s+vi|grand\s+theft\s+auto|metacritic|madden|half-life|"
    r"elder\s+scrolls"
)
_MUSIC = (
    r"headlin\w+|stagecoach|music\s+festival|concerts?|albums?|songs?|halftime\s+show|streams|tours?|anthem|"
    r"artists?\s+on\s+spotify|spotify\s+artists?|#1\s+hits?"
)
_TELEVISION = r"tv|season\s+\d+|s\d{1,2}|episodes?|series|snl|saturday\s+night\s+live|late\s+night|talk\s+shows?|sitcoms?"
_MATHS = (
    r"millennium\s+prize|riemann|navier[\s-]+stokes|hodge\s+conjecture|yang[\s-]+mills|p\s+(?:vs\.?|versus|=)\s+np|"
    r"birch\s+and\s+swinnerton|collatz|goldbach|twin\s+primes?|(?:\w+\s+)?conjecture"
)
_CHIPS = r"gpus?|a100|h100|h200|b200|gb200|rtx|ddr\d|dram|memory\s+chips?|semiconductors?|wafers?|quantum\s+comput\w+"
_DEALS = r"acquir\w+|acquisitions?|mergers?|takeovers?|take\s+over|buyouts?"
_BOARDROOMS = r"ceos?|headquarters|hq|layoffs?|antitrust|monopol\w+"
_FAILURES = r"defaults?|bankrupt\w*"
#: What the exchange's own regulator asks of the firms on it.
_LISTED = r"quarterly\s+(?:reports?|reporting|earnings)|securities\s+and\s+exchange"
_NATURE = (
    r"(?:rain)?forests?|trees?|deforestation|carbon\s+sink|species|extinct\w*|coral|reefs?|glaciers?|sea\s+ice|"
    r"ice\s+sheets?|arctic|antarctic\w*|climate|co2"
)
_ALIENS = r"aliens?|ufos?|uaps?|extraterrestrials?"
_PRESIDENCY = (
    r"white\s+house|presidential|oval\s+office|executive\s+orders?|"
    r"(?:democratic|republican)\s+(?:nominee|nomination)"
)
_SNOW = r"snows?|snowfall|snowstorms?|snowpack|blizzards?|avalanches?|ski|skiers?|skiing|winter\s+season"
#: Goods that cross a border, and what is charged for it.
_TRADE = r"tariffs?|trade\s+(?:deficit|surplus|balance|deals?|war)|container\s+volume|ports?\s+of"
#: What the New York exchange stands for: shares, and the economy they are bought in.
_MONEY = re.compile(
    r"\b(?:ipos?|stocks?|shares?|s&p|spx|spy|nasdaq|dow\s+jones|nyse|russell\s+2000|market\s+caps?|valuations?|etfs?|"
    r"largest\s+(?:\w+\s+)?company|(?:treasury|bond|note|year)\b.*\byields?|(?:treasury|yield)\s+(?:spread|curve)|"
    r"inflation|cpi|ppi|pce|gdp|recession|(?:interest|mortgage|funds|policy)\s+rates?|rates?\s+(?:cuts?|hikes?|decisions?|"
    r"changes?|hit)|central\s+banks?|unemployment|jobless|jobs|payrolls?|lab(?:or|our)\s+force|pmi|jolts|productivity|"
    r"(?:budget|fiscal)\s+(?:balance|deficit|surplus)|taxes|money|wall\s+street|earnings|gold|silver|usd|dxy|[a-z]{3}/[a-z]{3}|"
    r"circuit\s?breakers?|econom(?:y|ic)|bankrupt\w*|bank\s+failures?|take\b.*\bpublic|credit\s+rating|"
    rf"{_LISTED}|dividends?|outperforms?|overtakes?|worth\s+more)\b|\babove\s+\$"
)
#: What the Earth from orbit stands for under weather...
_PLANET = re.compile(
    rf"\b(?:{_NATURE}|temperatures?|hott?est|coldest|warm\w*|heat\w*|cold|el\s+ni[nñ]o|la\s+ni[nñ]a|roni|sea\s+levels?|"
    r"meteors?|asteroids?|droughts?|ozone|degrees|celsius|fahrenheit|weather|emissions?)\b"
)
#: ...and between countries: states, their offices, and what they do to each other.
_WORLD = re.compile(
    r"\b(?:elect\w*|by-elections?|governors?|mayor\w*|magistrate|premier|president|minister\w*|minister-president|"
    r"ministerpr[aä]sident|parliament\w*|legislat\w+|assembly|party|coalition|tribunal|referendum|king|queen|pope|leaders?|"
    r"countr(?:y|ies)|nations?|world(?!\s+(?:cup|series)\b)|global|international|un|unsc|military|troops|war|clash\w*|ceasefire|strikes?|"
    r"missiles?|nuclear|sanctions?|treaty|accords?|agreement|diplomatic|embassy|ambassador|inva\w+|annex\w*|territor\w+|"
    r"independence|sovereign\w*|captur\w+|rebels?|coup|under\s+\w+\s+control|g7|g20|brics|opec|usmca|iaea|iea|imf|foreign|"
    r"relations|peace|talks|middle\s+east|europe\w*|africa\w*|asia\w*|latin\s+america\w*|abroad|(?:re)?unification|hostages?|airspace|centcom|cartels?|pipeline|terror\w*)\b"
)
#: What the drug regulator's building stands for. An outbreak is not its doing.
_MEDICINE = re.compile(
    r"\b(?:fda|food\s+and\s+drug|vaccin\w+|drugs?|bla|medicines?|medications?|pills?|cures?|treatments?|therap\w+|"
    r"retatrutide|semaglutide|glp-?1\w*|psychedelics?|clinical\s+trials?)\b"
)
_SUBJECT_BACKDROPS: dict[str, tuple[tuple[re.Pattern[str], str], ...]] = {
    section: tuple((re.compile(rf"\b(?:{words})\b"), entity_key) for words, entity_key in subjects)
    for section, subjects in {
        "domain-fallback-tech": (
            (_SPACE, "batch2-space-race"),
            (_GAMES, "batch4-game-awards-2026"),
            (_ALIENS, "us-uap-observatory"),
            (_NATURE, _EARTH),
            (_MATHS, "batch4-unsolved-big-problems"),
            (r"searched|year\s+in\s+search", "batch6-google-year-in-search-2026"),
            (_CHIPS, "batch5-big-tech-deals-hardware"),
            (rf"{_DEALS}|{_BOARDROOMS}", "batch4-ai-and-big-tech-race"),
            (rf"(?:ai|a\.i\.)(?=\W.*\b(?:{_FAILURES}))", "batch9-tech-shocks-ai-bankruptcies"),
            (_FAILURES, "nyse-ipo-exchange"),
            (r"market\s+caps?|largest\s+(?:\w+\s+)?company|valuations?", "nyse-ipo-exchange"),
        ),
        "domain-fallback-weather": (
            (_SNOW, "batch8-climate-water-energy"),
            (r"(?:super)?volcan\w+|eruptions?|erupts?", "batch9-big-one-cosmic-risks"),
        ),
        "domain-fallback-economics": (
            (r"crude|oil|wti|brent|petroleum|opec|gasoline|diesel|(?<!natural[ -])gas|refiner(?:y|ies)", "wti-crude-oil-pumpjack"),
            (r"european\s+central\s+bank|ecb|euro\s?zone|euro\s+area", "team-europe-flag"),
            (r"fed|fomc|federal\s+reserve|sofr", "public-fed-and-macro"),
            (_CHIPS, "batch5-big-tech-deals-hardware"),
            (rf"{_DEALS}|{_BOARDROOMS}", "batch4-ai-and-big-tech-race"),
            (_GAMES, "batch4-game-awards-2026"),
            (_SNOW, "batch8-climate-water-energy"),
            (_TRADE, "ocean-container-shipping"),
        ),
        "domain-fallback-football": (
            (r"college|cfp|cfb|ncaa\w*|heisman|fbs|fcs", "batch8-nfl-conference-division-races"),
        ),
        "domain-fallback-mma": ((r"\w+", "batch9-ufc-boxing"),),
        # A ship stands for shipping. Anything else between countries gets the Earth from orbit.
        "domain-fallback-geopolitics": (
            (
                r"strait|canal|ships?|shipping|vessels?|tankers?|cargo|ports?|red\s+sea|freight",
                "ocean-container-shipping",
            ),
        ),
        "domain-fallback-politics": (
            (_PRESIDENCY, "public-2028-presidential"),
        ),
        "domain-fallback-entertainment": (
            (_GAMES, "batch4-game-awards-2026"),
            (_DEALS, "batch4-ai-and-big-tech-race"),
            (r"podcasts?", "batch3-stage-and-cover"),
            (_MUSIC, "batch8-music-and-grammys-2026"),
            (r"critics\s+choice", "batch9-critics-choice-oscars"),
            (r"bond\s+girl|james\s+bond|007", "public-next-james-bond"),
            (r"searched|year\s+in\s+search", "batch6-google-year-in-search-2026"),
            (r"cast|films?|movies?|sequel|trailer", "batch3-cast-delayed-cancelled"),
            (_TELEVISION, "batch8-tv-and-gaming-2026"),
        ),
    }.items()
}

#: What a stock search cannot show. It answered "Riemann hypothesis" with letter blocks
#: that spell WHEN, and a graphics chip's rental price with a crane (#14080). A verified
#: picture of the topic stands there instead, whatever stock photo was stored.
_STOCK_CANNOT_SHOW = re.compile(
    rf"\b(?:{_SPACE}|{_GAMES}|{_MATHS}|{_CHIPS}|{_DEALS}|{_ALIENS}|{_FAILURES}|european\s+central\s+bank|ecb|albums?)\b",
    re.IGNORECASE,
)
#: A picture that shows one thing needs that thing in the title. Each of these is also some
#: section's stand-by or is registered under a loose phrase ("by november 30"). Judges shown
#: 500 markets they had not seen called the New York exchange wrong on corn yields, app
#: downloads and maple syrup, so a title that fits none of them has no picture (227: A).
_PICTURE_SHOWS: dict[str, tuple[re.Pattern[str], str | None]] = {
    # Heat and drought get the Earth from orbit. A quake has no picture of its own.
    "noaa-lightning-storm": (
        re.compile(
            r"\b(?:\w*storms?|lightning|thunder\w*|hurricanes?|tornado\w*|cyclones?|typhoons?|rain\w*|flood\w*|hail|"
            # A city's day is weather. The planet's year is not.
            r"(?:highest|lowest|high|low)\s+temperatures?)\b"
        ),
        _EARTH,
    ),
    "nersc-data-center": (
        re.compile(
            r"\b(?:a\.?i\.?|agi|intelligence|kimi|llama|qwen|optimus|ransomware|qubits?|quantum|gpus?|chips?|llms?|models?|openai|anthropic|claude|gemini|chatgpt|gpt\S*|grok|xai|deepseek|mistral|comput\w*|"
            r"data\s+cent\w+|servers?|aws|azure|openrouter|tokens?|last\s+exam|cisa|outages?|telecom\w*|cloud|software|internet|"
            r"cyber\w*|hack\w*|tech\w*|benchmark\w*|turing|superintelligence)\b"
        ),
        None,
    ),
    "the-grammy-awards": (re.compile(r"\bgrammys?\b"), "batch8-music-and-grammys-2026"),
}
#: Words for something else: a dentist's canal is not Panama's, and "(SNOW)" is a share.
_IDIOMS = re.compile(
    r"\([A-Z]{1,5}\)|\b(?i:root\s+canals?|storm\s+drains?|oil\s+of\s+olay|(?:olive|palm|cooking)\s+oil|(?:heart|aortic)\s+valves?)\b"
)


#: "Oscar Piastri" and "Emmy Rossum" are people. An award stands before what is won or asked of it.
_AWARD_OR_PERSON = re.compile(
    r"\b(?:Oscar|Emmy)(?=\s+(?:de\s+)?[A-Z])(?!\s+(?:Best|Nom\w+|Win\w*|Awards?|Hosts?|Ratings|Race|Ceremony|Night|For|In|"
    r"Odds|History|Categor\w+|Viewers\w*|Telecast|Broadcast|Season|Snubs?|Contenders?|Statuette|Shortlist|Outstanding|"
    r"Actor|Actress|Picture|Director|Campaign|Count|Vot\w+|Show|TV)\b)"
)


def _that_shows(entry: dict[str, str] | None, title: str | None) -> dict[str, str] | None:
    """The entry when its picture fits the title, else the one that stands in for it."""
    low = (title or "").lower()
    for key, (shown, instead) in _PICTURE_SHOWS.items():
        reg = _load_verified_register()
        if entry and entry["url"] == reg.get(f"key:{key}", {}).get("url") and not shown.search(low):
            fits = instead and (instead != _EARTH or _PLANET.search(low))
            return reg.get(f"key:{instead}") if fits else None
    return entry


def _new_york_stands_for(name: str | None) -> bool:
    """The exchange's front is for shares and for the American economy, not for Japan's or Ohio's."""
    text = name or ""
    if _TICKER_RE.search(text) or re.search(r"\b(?:ipos?|etfs?)\b", text, re.IGNORECASE):
        return True
    elsewhere = names_another_country(text, _DISCOVER_COUNTRY_ISO) or names_an_american_place(text)
    return bool(_MONEY.search(text.lower())) and not elsewhere


#: A town's trains or a bridge: we hold no picture of them, and the Capitol is not one.
_LOCAL_WORKS = re.compile(
    r"\b(?:rail|trains?|transit|subway|skyline|light\s+rail|amtrak|airport|highway|bridge|tunnel|ferry)\b",
    re.IGNORECASE,
)
#: The states together, or the country's rank among others: the flag, not the building where laws are made.
_EVERY_STATE = re.compile(
    r"\b(?:which|where|how\s+many)\b.*\bstates\b|\bstate\s+legislat\w+|\bgovernors?\s+combo\b|"
    r"\b(?:closest|tightest|which|how\s+many)\b.*\bgovernors?\s+races?\b|"
    r"\b(?:us|u\.s\.)\s+(?:rank|test\s+scores)\b"
)
#: A title that asks for somebody is about the contest, not about one person in its field.
_ASKS_FOR_SOMEBODY = re.compile(
    r"\b(?:who|winners?|champions?|nominees?|nomination|mvp|rookie\s+of\s+the\s+year|player\s+of\s+the\s+year|"
    r"coach\s+of\s+the\s+year|cy\s+young|heisman|ballon\s+d['’]or|headliners?|cast|next\s+\w+|leaders?|award)\b",
    re.IGNORECASE,
)
#: "What will A say?": the answers are words, and "China" among them is no subject.
_ANSWERS_ARE_WORDS = re.compile(
    r"\bwhat\s+(?:will|did|does)\b.*\b(?:say|said|mention(?:ed)?|brought\s+up|discussed)\b|\bmentions\b|"
    r"\bwords?\b.*\bsaid\b|\bsaid\s+during\b",
    re.IGNORECASE,
)
#: "Will Roe win MVP?" and "Roe out as leader?" ask about Roe, whoever that is.
_ABOUT_ONE_NAME = re.compile(r"^(?:Will|Does|Is|Can)\s+[A-Z]|\bout\s+as\b")
_NATIONAL_ECONOMY = re.compile(
    r"\b(?:(?:reserve|central|national)\s+bank|gdp|inflation|cpi|ppi|pmi|interest\s+rates?|unemployment|recession|"
    r"yields?|gilts?|bunds?|exports?|imports?|retail\s+sales|trade\s+(?:surplus|deficit|balance)|dollari[sz]ation|currency|"
    r"national\s+budget|budget\s+(?:balance|deficit|surplus)|exchange\s+rate|housing\s+starts|rates?\s+(?:cuts?|hikes?|decisions?|changes?))\b",
    re.IGNORECASE,
)


#: "Black Panther 3: Cast" and "Natural Gas (NG)" look like names. A work stands before
#: that colon, and a listed company or commodity before that ticker. An auction is of the lot.
_NAME_OF_NO_PERSON = re.compile(
    r"^[^:]+:\s*(?i:cast|headliners?|director|villain|soundtrack)\b|\([A-Z]{1,5}\)|\b(?:Inc|Corp|Ltd|PLC)\b|\bSale\s+Price\b|"
    r"^Critics\s+Choice\s+Award|\b(?i:valuation|market\s+cap)\b"
)


def _title_names_a_person(name: str | None) -> bool:
    """The title itself, read without its field: a leader is not the subject of "MVP winner?"."""
    if not name or _NAME_OF_NO_PERSON.search(name):
        return False
    rest = without_things_named_after(_CLUBS_BY_CONTEST.without_names(without_countries(name, _DISCOVER_COUNTRY_ISO)))
    alone = classify_market_visual_subject(rest)
    return (
        (alone.kind == "person" and reads_as_a_full_name(alone.label))
        or _mentions_a_known_person(rest)
        or any(reads_as_a_full_name(span) for span in _possible_names(rest))
    )


def _lookup_domain_fallback_entry(
    name: str | None,
    category: str | None,
    subject: VisualSubject,
    bank: str | None = None,
) -> tuple[dict[str, str], bool] | None:
    """Return `(entry, is_ceremony_art)` ONLY when domain or ceremony positively matches.

    Never falls through to a catch-all photo on unclassified, `crypto`, or `unknown`
    markets. Whether the title names a person is the caller's check: a general picture
    beside somebody's name reads as a picture of them.
    """
    reg = _load_verified_register()
    title_low = _AWARD_OR_PERSON.sub(" ", _IDIOMS.sub(" ", name or "")).lower()
    if bank not in {None, "eu"}:  # the ECB is there too, and the card is not about it
        title_low = re.sub(r"\b(?:ecb|european\s+central\s+bank)\b", " ", title_low)
    cat_low = (category or "").strip().lower()

    if cat_low in {"crypto", "cryptocurrency"} and not re.search(r"\bipos?\b", title_low):
        return None

    # Awards ceremonies positively match TMDB ceremony trophy art
    if _AWARDS_CEREMONY_RE.search(title_low):
        alias = "domain-fallback-music" if "grammy" in title_low else "domain-fallback-entertainment"
        own = next((reg.get(award) for award in ("golden globes", "emmys") if award[:-1] in title_low), None)
        entry = own or reg.get(_fold_ascii(alias))
        return (entry, True) if entry else None

    # A work with no poster of its own gets its topic, never letters (227: A).
    if subject.kind in {"film", "song"} and (
        cat_low in {"", "unknown", "other", "entertainment", "music", "culture"}
        or _SCREEN_CUE_RE.search(title_low)
        or _MUSIC_TITLE_RE.search(title_low)
    ):
        if subject.kind == "song":
            entity_key = "batch8-music-and-grammys-2026"
        elif re.search(rf"\b(?:{_GAMES}|games?\s+(?:awards?|of\s+the\s+year))\b", title_low):
            entity_key = "batch4-game-awards-2026"
        elif re.search(rf"\b(?:{_TELEVISION}|season|show|idol|survivor|bachelor\w*)\b", title_low):
            entity_key = "batch8-tv-and-gaming-2026"
        else:
            entity_key = "batch3-cast-delayed-cancelled"
        entry = reg.get(f"key:{entity_key}")
        return (entry, False) if entry else None

    alias: str | None = None
    # A club's name can be a word for weather ("Seattle Storm"), so the sport speaks first.
    sport = read_contest(name, category).sport or (None if cat_low else _CLUBS_BY_CONTEST.sport_of(name or ""))
    # With no section, "Melbourne Storm" and "Rain Man" are no weather.
    a_stray_word = cat_low in {"", "unknown", "other", "general"} and (is_a_pairing(name) or is_only_a_name(name))
    if sport and cat_low in {"", "sports", "unknown", *_SPORTS_IMAGE_CATEGORIES}:
        alias = _DISCOVER_DOMAIN_FALLBACK_ALIASES.get(sport)
    elif cat_low in {"ufc", "boxing"} or re.search(r"\b(?:ufc|mma|boxing)\b", title_low):
        alias = "domain-fallback-mma"
    elif re.search(r"\bipos?\b", title_low):
        alias = "domain-fallback-economics"
    elif cat_low not in _SPORTS_IMAGE_CATEGORIES | _SCREEN_SECTIONS and re.search(r"\bfda\b", title_low):
        alias = "domain-fallback-health"
    elif (
        cat_low not in _SPORTS_IMAGE_CATEGORIES | _SCREEN_SECTIONS
        and not a_stray_word
        and _WEATHER_KEYWORD_RE.search(title_low)
    ):
        alias = "domain-fallback-weather"
    elif _TECH_KEYWORD_RE.search(title_low):
        alias = "domain-fallback-tech"
    elif _GEOPOLITICS_KEYWORD_RE.search(title_low):
        alias = "domain-fallback-geopolitics"
    elif _ECONOMICS_KEYWORD_RE.search(title_low):
        alias = "domain-fallback-economics"
    elif _POLITICS_KEYWORD_RE.search(title_low):
        alias = "domain-fallback-politics"
    elif cat_low in _DISCOVER_DOMAIN_FALLBACK_ALIASES:
        alias = _DISCOVER_DOMAIN_FALLBACK_ALIASES[cat_low]
    elif (
        cat_low in {"", "unknown", "other"}
        and not _SCREEN_CUE_RE.search(title_low)
        and re.search(rf"\b(?:{_GAMES}|{_MATHS}{'' if a_stray_word else f'|{_SPACE}|{_ALIENS}'})\b", title_low)
    ):
        alias = "domain-fallback-tech"

    if not alias:
        return None
    if alias == "domain-fallback-geopolitics" and (
        names_an_american_place(name) or is_about_a_seat_in_congress(name)
    ):
        alias = "domain-fallback-politics"
    if alias == "domain-fallback-politics":
        # Washington's buildings stand for Washington, not for Ohio or for Paris.
        if names_another_country(name, _DISCOVER_COUNTRY_ISO) and not is_an_act_of_congress(name):
            alias = "domain-fallback-geopolitics"
        elif (
            (names_an_american_place(name) or _EVERY_STATE.search(title_low))
            and not is_about_a_seat_in_congress(name)
            and (entry := reg.get("key:team-usa-flag"))
        ):
            return entry, False
        elif _LOCAL_WORKS.search(title_low) or re.search(r"\bpandemics?\b|\bin\s+the\s+headlines\b", title_low):
            return None
        elif not is_about_washington(name):
            alias = "domain-fallback-geopolitics"
    if bank == "":  # "Fed vs. BOJ": neither bank's building
        title_low = re.sub(r"\b(?:fed|federal\s+reserve)\b", " ", title_low)
    if alias == "domain-fallback-tech" and NOT_THE_COMPANY.search(title_low) and (entry := reg.get(f"key:{_EARTH}")):
        return entry, False
    # "Sun Belt" and "SEC" say college without the word.
    if alias == "domain-fallback-football" and read_contest(name, category).league == "ncaa":
        title_low = f"college {title_low}"
    for subject_re, entity_key in _SUBJECT_BACKDROPS.get(alias, ()):
        if subject_re.search(title_low) and (entry := reg.get(f"key:{entity_key}")):
            return entry, False
    if cat_low == "esports" and (entry := reg.get("key:batch4-game-awards-2026")):
        return entry, False
    if alias in {"domain-fallback-mma", "domain-fallback-entertainment"}:
        # Those names in the register are one fighter's portrait and the Oscar statuette.
        return None
    if alias == "domain-fallback-geopolitics":
        fits = names_another_country(name, _DISCOVER_COUNTRY_ISO) or _WORLD.search(title_low)
        entry = reg.get(f"key:{_EARTH}") if fits else None
        return (entry, False) if entry else None
    if alias == "domain-fallback-economics" and not _new_york_stands_for(name):
        return None
    if alias == "domain-fallback-health" and not _MEDICINE.search(title_low):
        return None
    entry = _that_shows(reg.get(_fold_ascii(alias)), name)
    return (entry, False) if entry else None


_SEASON_SUFFIX_RE = re.compile(
    r"\s*(?:[:·\-–—]\s*|\(\s*)season\s+\d+\s*\)?\s*$",
    re.IGNORECASE,
)


def _append_candidate_with_song_parts(candidates: list[str], value: str | None) -> None:
    if not value:
        return
    cleaned = value.strip()
    if not cleaned:
        return
    if cleaned not in candidates:
        candidates.append(cleaned)
    season_stripped = _SEASON_SUFFIX_RE.sub("", cleaned).strip()
    if season_stripped and season_stripped != cleaned and season_stripped not in candidates:
        candidates.append(season_stripped)
    if " - " in cleaned:
        song_part, artist_part = cleaned.split(" - ", 1)
        for part in (song_part.strip(), artist_part.strip()):
            if part and part not in candidates:
                candidates.append(part)


def _named_person(subject: VisualSubject, name: str | None) -> str | None:
    """Only enforce a full name when we identified a person, not a whole event."""
    if subject.kind != "person" or subject.label == name:
        return None
    label = subject.label
    # Some headline patterns capture the opening verb ("Will J.D. Vance ...").
    # Keep a real first name in a leader label or in "Will Will Smith ...".
    if (
        (name or "").startswith(label + " ")
        and label.startswith("Will ")
        and label.count(" ") >= 2
    ):
        label = label[5:]
    return _fold_ascii(label)


_NBA_HEADSHOT = "https://a.espncdn.com/i/headshots/nba/players/full/"


def _is_player_headshot(url: str | None) -> bool:
    return bool(
        url
        and url.startswith(
            (
                _NBA_HEADSHOT,
                "https://a.espncdn.com/i/headshots/college-football/players/full/",
                "https://a.espncdn.com/i/headshots/nfl/players/full/",
                "https://a.espncdn.com/i/headshots/nhl/players/full/",
            )
        )
    )


_NFL_TOTAL = re.compile(
    r"Pro Football: (.+) (20[0-9]{2})-([0-9]{2}) Regular Season "
    r"((?:Passing|Rushing|Receiving) (?:Yards|Touchdowns)|Receptions)"
)


def _nfl_total_portrait(
    match: re.Match[str], outcomes: list[dict[str, Any]], reg: dict[str, dict[str, str]]
) -> dict[str, str] | None:
    """A season total names the athlete in the title. Its leader is a number."""
    if (int(match[2]) + 1) % 100 != int(match[3]):
        return None
    unit = match[4].lower().replace("touchdowns", "TDs")
    rung = re.compile(r"[0-9]+(?:,[0-9]{3})*(?:\.5)?\+ " + re.escape(unit))
    if not outcomes or not all(
        isinstance(o, dict) and rung.fullmatch(str(o.get("name") or "")) for o in outcomes
    ):
        return None
    player = reg.get(_fold_ascii(match[1]))
    if not player or player.get("kind") != "person" or player.get("presentation") != "portrait":
        return None

    # These previously registered portraits predate the player_sport field.
    # Only preserve the same exact title subject, never a fragment or another leader.
    if not player.get("player_sport"):
        if match[1] == "Jaxson Dart" and reg.get("key:jaxson-dart") is player:
            return player
        if player["verified_subject"].startswith(match[1] + ", NFL ") and player["url"].startswith(
            "https://a.espncdn.com/i/headshots/nfl/players/full/"
        ):
            return player
        return None
    if (
        player.get("player_sport") != "football"
        or player.get("verified_subject") != f"{match[1]}, NFL player"
    ):
        return None
    photo = re.fullmatch(
        r"https://a\.espncdn\.com/i/headshots/nfl/players/full/([1-9][0-9]*)\.png",
        player.get("url", ""),
    )
    if not photo or player.get("source_page") != f"https://www.espn.com/nfl/player/_/id/{photo[1]}":
        return None
    return player


def _lookup_verified_entry(
    name: str | None,
    subject: VisualSubject,
    top_outcomes: list[dict[str, Any]] | None = None,
    *,
    category: str | None = None,
    exact_only: bool = False,
) -> dict[str, str] | None:
    reg = _load_verified_register()
    if match := _NFL_TOTAL.fullmatch(name or ""):
        if (category or "").strip().lower() != "football":
            return None
        return _nfl_total_portrait(match, top_outcomes or [], reg)
    candidates: list[str] = []
    _append_candidate_with_song_parts(candidates, subject.label)
    # Only the leader lends its picture (#14080). The card's big number is the
    # leader's: "Nscale 28%" under the logo of the firm in second place misleads.
    leader = _first_meaningful_outcome_name(top_outcomes)
    whole = a_side_by_its_surname(name, leader)
    if whole and (reg.get(_fold_ascii(whole)) or {}).get("kind") == "person":
        leader = whole
    _append_candidate_with_song_parts(candidates, leader)
    if name:
        _append_candidate_with_song_parts(candidates, name)

    # A shorter phrase or a second name must not override the full subject.
    person = _named_person(subject, name)

    # Exact alias match first
    for cand in candidates:
        norm = _fold_ascii(cand)
        if norm in reg:
            # A full name alone can identify a namesake in another sport.
            sport = reg[norm].get("player_sport")
            if sport:
                if sport != (category or "").strip().lower():
                    continue
                if norm not in (person, _fold_ascii(leader), _fold_ascii(name)):
                    continue
            # Do not treat a fragment split off a song label as a player.
            elif reg[norm]["url"].startswith(_NBA_HEADSHOT) and norm not in (
                person, _fold_ascii(leader), _fold_ascii(name)
            ):
                continue
            if person and reg[norm]["kind"] == "person" and norm != person:
                continue
            if reg[norm]["kind"] == "person" and (
                norm != _fold_ascii(leader) and has_an_equal(name, cand) or joins_two_names(cand, norm)
            ):
                continue
            if _is_a_singer_in_a_contest(reg[norm], norm, name, category):
                continue
            if not _work_is_meant(reg[norm], norm, name, category, _fold_ascii(leader)):
                continue
            if _that_shows(reg[norm], name) is not reg[norm]:
                continue
            return reg[norm]

    if exact_only:
        return None

    # Substring phrase match on longer registered aliases (>= 8 chars) against market title
    norm_title = f" {_fold_ascii(name)} "
    if len(norm_title) > 4:
        for alias_norm, entry in reg.items():
            if alias_norm in norm_title and len(alias_norm) >= 8 and f" {alias_norm} " in norm_title:
                if entry["kind"] == "person":
                    # A longer headline can mention a different player, so the player has to be its
                    # subject in the player's own sport: "How many points will A average?"
                    if (entry.get("player_sport") or entry["url"].startswith(_NBA_HEADSHOT)) and (
                        entry.get("player_sport", "basketball") != (category or "").strip().lower()
                        or _ASKS_FOR_SOMEBODY.search(name or "")
                        # A season total checks its rows first, in `_named_field_portrait`.
                        or "regular season" in (name or "").lower()
                    ):
                        continue
                    if person and alias_norm != person:
                        continue
                    # A bare title can mention a relative without matching a
                    # headline template (e.g. "Pat Doe Jr. for governor?").
                    tail = norm_title.partition(f" {alias_norm} ")[2]
                    if _PERSON_SUFFIX.match(tail) or joins_two_names(name, alias_norm):
                        continue
                    if re.match(r"(?:act|law|tax|rule|bill)\b", tail) and not _mentions_a_known_person(
                        without_things_named_after(name or "")
                    ):
                        continue  # "the Ann Lee Act"
                # A guest, a venue or a target lends no picture: "Will A open for B?"
                asked = _A_CHARACTERS_FATE.sub("", name or "") if entry["kind"] == "film" else name
                if entry["kind"] != "topic" and not names_first(asked, alias_norm, a_person=entry["kind"] == "person"):
                    continue
                # "Which company buys B?" has its leader's number, and B is not the leader.
                if (
                    entry["kind"] in {"organization", "person"}
                    and leader
                    and _ASKS_WHO_RE.search(name or "")
                    and not _is_who_acts(alias_norm, norm_title)
                ):
                    continue
                if is_the_other_side(name, leader, alias_norm) or _that_shows(entry, name) is not entry:
                    continue
                if not _work_is_meant(entry, alias_norm, name, category, _fold_ascii(leader)):
                    continue
                return entry
    return None


#: "Will Jules Vaughn die in Euphoria?" is about the show.
_A_CHARACTERS_FATE = re.compile(r"^Will\s+(?:[A-Z][\w'’.-]*\s+){1,3}(?:die|survive|be\s+killed(?:\s+off)?)\s+in\s+")


def _is_who_acts(alias: str, title: str) -> bool:
    """ "What will A say?" and "Who will A fight?" are about A, whoever leads the answers."""
    return bool(re.search(rf" (?:what|who|whom|which) will {re.escape(alias)} | (?:vote for|confirm) {re.escape(alias)} ", title))


_SCREEN_CUE_RE = re.compile(
    r"\b(?:films?|movies?|tv|shows?|series|season|episodes?|netflix|hbo|hulu|disney\+?|prime\s+video|box\s+office|"
    r"trailer|cast|renewed|cancell?ed|premieres?|rotten\s+tomatoes|streaming|sequel|poster|oscars?|emmys?|"
    r"golden\s+globes?|best\s+(?:picture|director|actor|actress))\b",
    re.IGNORECASE,
)
#: What may follow a one-word title that is a show's or a film's: nothing, a stop, or what shows do.
_WORK_GOES_ON = re.compile(
    r"['’]s\b|\s*$|\s*[,.:;?!)\]\"”&/-]|\s+\d|\s+(?i:s\d+|win|wins|won|be|is|are|to|get|gets|season|episodes?|movie|film|"
    r"finale|spin-?off|reboot|scores?|gross\w*|open|opens|opening|rotten|premieres?|releases?|released|returns?|renewed|"
    r"cancell?ed|sequel|trailer|cast|or|and|vs|beat|beats|have|has|hit|hits|make|makes|reach|stay|debut|debuts|on|at|in|for|"
    r"before|after|by\s+\d+|box|top|tops|nominated|earn|earns|receive|receives|come|comes|end|ends|ending|winners?|lead|leads|"
    r"worldwide|domestic|global|new|songs?|soundtrack)\b|"
    # "Survivor Series" is wrestling, and "Euphoria by A. Roe" is a song.
    r"\s+series\b|\s+by\s+(?:[a-z]|January|February|March|April|May|June|July|August|September|October|November|December)"
)
#: Under entertainment a one-word title is the show, unless the words make it something else.
_NOT_THE_WORK = re.compile(
    r"\s+(?:package|pay|intelligence|sweeteners?|albums?|singles?|of|with|list|boardwalk|beach|night|morning|evening|afternoon|by\s+(?!January|February|March|April|May|June|July|August|September|October|November|December)[A-Z]|"
    r"(?!Season|Part|Movie|Volume|Vol|Chapter|Finale|Reunion|Spin|Reboot|Cast|Box|Best|Rotten|Score|Win|Winner|Premiere|Renewed|"
    r"Cancel|Release|Host|Episode|Trailer|Sequel|Worldwide|Domestic|Opening|Gross|Emmy|Oscar|Golden|S\d|[IVX]+\b)[A-Z])"
)
_WEEKDAYS = frozenset({"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"})
_QUOTED_RE = re.compile(r'["“]([^"”]+)["”]')
_ASKS_WHO_RE = re.compile(r"\b(?:who|whom|which|what)\b", re.IGNORECASE)
_ASKS_WHEN_RE = re.compile(r"\b(?:which|what)\s+(?:day|weekday)\b|^when\b", re.IGNORECASE)


def _is_a_singer_in_a_contest(entry: dict[str, str], alias: str, name: str | None, category: str | None) -> bool:
    """ "Drake" wins a basketball conference as a school, and sings at half-time as himself."""
    return (
        " " not in alias
        and (category or "").strip().lower() in _SPORTS_IMAGE_CATEGORIES
        and bool(re.search(r"\b(?:singer|rapper|musician)\b", entry.get("verified_subject") or ""))
        and not re.search(r"\b(?:half-?time|perform\w*|anthem|concert|sings?)\b", name or "", re.IGNORECASE)
    )


def _work_is_meant(
    entry: dict[str, str], alias: str, name: str | None, category: str | None, leader: str | None = None
) -> bool:
    """A work's name can be a plain word ("Wednesday", "Severance", "Wildwood").

    Its poster needs a second sign: quotation marks, a word for a screen, or the section.
    """
    if entry["kind"] not in {"film", "song"}:
        return True
    title = name or ""
    if entry["kind"] == "film":
        a_song = re.search(rf"(?i:[\"“]{re.escape(alias)}[\"”]\s+by)\s+[A-Z]", title)
        if a_song or ((category or "").strip().lower() == "music" and not _SCREEN_CUE_RE.search(title)):
            return False
    if alias in _WEEKDAYS and alias != leader and re.search(rf"(?i:\b{alias}['’]s)\s+[A-Z]", title):
        return False  # "Wednesday's SmackDown"
    quoted = _fold_ascii(" ".join(_QUOTED_RE.findall(title)))
    if f" {alias} " in f" {quoted} ":
        return True
    own_words = [word for word in alias.split() if word not in {"the", "a", "an", "of", "and", "to"}]
    # "Severance package", "Obsession with a toy" and "Euphoria by A. Roe" are not the shows.
    rest = re.search(rf"(?i:\b{re.escape(own_words[0])}\b)(.*)", title) if len(own_words) == 1 else None
    section = (category or "").strip().lower()
    screen = section in _SCREEN_SECTIONS
    if rest and (_NOT_THE_WORK.match(rest[1]) if screen else not _WORK_GOES_ON.match(rest[1])):
        return False
    # "decline the invite", "his debut season": a title has a capital.
    if rest and rest[0][0].islower() and alias != leader:
        return False
    if alias in _WEEKDAYS and re.search(rf"(?i:\b(?:by|on|before|until|this|next|last|every)\s+{alias}\b)", title):
        return False
    if alias in _WEEKDAYS and not rest and _ASKS_WHEN_RE.search(title):
        return False  # "Which day will the shutdown end?" and the option is Wednesday
    if alias != leader and _another_work_first(alias, title):
        return False
    if screen or section == "music" and entry["kind"] == "song":
        return True
    if section in {"", "other", "unknown", "general"}:
        # With no section, a name of several words is the work's own, and so is "The Simpsons"
        # with its capital in mid-sentence.
        in_capitals = alias.startswith("the ") and re.search(r"[a-z,]\s+The\s+[A-Z]", title)
        if len(own_words) > 1 or in_capitals:
            return True
    return bool(_SCREEN_CUE_RE.search(title) or _MUSIC_TITLE_RE.search(title) or _AWARDS_CEREMONY_RE.search(title))


def _another_work_first(alias: str, title: str) -> bool:
    """ "Will Wednesday surpass Stranger Things?" is about Wednesday."""
    folded = f" {_fold_ascii(title)} "
    at = folded.find(f" {alias} ")
    if at <= 0:
        return False
    before = folded[: at + 1]
    in_capitals = {word.strip("\"'“”‘’.,:;?!()") for word in title.split() if word[:1].isupper() or word[:1] in "\"“"}
    return any(
        entry["kind"] == "film" and ":" not in other and other != alias and f" {other} " in before
        and {part for part in other.split() if len(part) > 3}.issubset(map(_fold_ascii, in_capitals))
        for other, entry in _load_verified_register().items()
    )


def _presentation_for_url(url: str, fallback: str = "photo") -> str:
    if _url_host_matches(url, "espncdn.com") and "/teamlogos/" in url:
        return "logo"
    if _url_host_matches(url, "flagcdn.com"):
        return "logo"
    if _url_host_matches(url, "espncdn.com") and "/headshots/" in url:
        return "portrait"
    if _url_host_matches(url, "tvmaze.com"):
        return "portrait"
    if _url_host_matches(url, "archive.org", "coverartarchive.org"):
        return "cover"
    return fallback


# A stock veto is deliberately weaker evidence than an identity match. A
# possible name can withhold a photograph, never select somebody's portrait.
_NAME_SPAN = re.compile(
    rf"(?<![\w'’]){_PERSON_TOKEN}(?:\s+{_PERSON_TOKEN}){{1,5}}"
    rf"(?:,\s+(?i:{_PERSON_SUFFIX.pattern})\.?(?:['’]s)?)?(?!\w)"
)
_NAME_PREFIXES = frozenset([
    "how", "will", "does", "did", "is", "are", "was", "can", "could", "would", "should", "what", "who", "which", "when", "where", "why",
    "next", "first", "last", "best", "most", "many", "before", "after", "the", "this", "president", "senator", "governor",
    "prime", "minister", "mr", "mrs", "ms", "dr", "ceo",
])
_NON_NAME_WORDS = frozenset([
    "new", "election", "presidential", "senate", "house", "governor", "mayor", "minister", "prime", "president",
    "federal", "supreme", "state", "national", "central", "bank", "reserve", "power", "balance", "annual", "monthly",
    "inflation", "price", "oil", "rate", "rates", "high", "low", "winner", "championship", "cup", "finals", "open",
    "tour", "prize", "tennis", "market", "series", "league", "champion", "top", "grand", "prix", "airport", "holdings",
    "secretary", "government", "drought", "dozen", "season", "model", "flight", "technologies", "to", "reach", "searched",
    "january", "february", "march", "april", "june", "july", "august", "september", "october", "november", "december",
    "aerospace", "labs", "lab", "fest", "festival", "mining", "robotics", "airlines", "motors", "studios",
    "industries", "ventures", "systems", "health", "healthcare", "energy", "pharma", "pharmaceuticals", "therapeutics",
    "software", "networks", "financial", "logistics", "origin", "wave", "middle", "embassy", "billboard", "world",
    "song", "album", "conference", "game", "all-star", "valley", "compute", "corp", "inc", "llc", "ltd",
])
_DIRECTION_PREFIX_WORDS = frozenset([
    "north", "south", "east", "west", "northern", "southern", "eastern", "western",
])


_TOPIC_SURNAME_WORDS = frozenset(["price"])
_NON_PERSON_PRICE_PREFIX = frozenset([
    "bitcoin", "btc", "ethereum", "eth", "solana", "sol", "crypto", "gold", "silver",
    "copper", "oil", "crude", "gas", "diesel", "wheat", "corn", "sugar", "coffee",
    "egg", "eggs", "stock", "share", "sale", "spot", "target", "housing", "home",
    "house", "rent", "ticket", "closing", "opening", "average", "retail", "wholesale",
    "floor", "ceiling", "list", "ask", "bid", "strike", "median", "gasoline",
])
_PRICE_QUOTE_TAIL = re.compile(
    r"^\s*(?:above|below|over|under|on|at|by|for|to\s+(?:reach|hit|close|end))\b.*?(?:\$\s*\d|\d)",
    re.IGNORECASE,
)


def _possible_name(span: str, *, tail: str = "") -> bool:
    tokens = span.split()
    # Validate the name without mistaking a final Roman suffix for an
    # acronym. Keep the full span for all identity and portrait lookups.
    has_suffix = False
    if len(tokens) >= 3 and _PERSON_SUFFIX.fullmatch(tokens[-1].rstrip(".")):
        tokens.pop()
        tokens[-1] = tokens[-1].rstrip(",")
        has_suffix = True
    if len(tokens) < 2:
        return False
    # Check the verified register BEFORE rejecting topic words so a registered
    # person whose name overlaps a topic word (e.g. "Price") is never dropped.
    entry = _load_verified_register().get(_fold_ascii(span))
    if entry:
        return entry["kind"] == "person"
    if any(t.isupper() and len(t) > 1 and "." not in t for t in tokens):
        return False
    if any(t.lower() in _NON_NAME_WORDS for t in tokens[:-1]):
        return False
    if tokens[0].lower() in _DIRECTION_PREFIX_WORDS:
        return False
    last_low = tokens[-1].lower()
    if last_low in _NON_NAME_WORDS and not has_suffix:
        if last_low not in _TOPIC_SURNAME_WORDS:
            return False
        if tokens[0].lower() in _NON_PERSON_PRICE_PREFIX or _PRICE_QUOTE_TAIL.match(tail):
            return False
    return not is_nation(span) and _looks_like_person_name(f"{tokens[0]} {tokens[-1]}")


def _mentions_person(title: str | None) -> bool:
    """Catch names anywhere in a question, independently of the governing verb."""
    return bool(title) and (_mentions_a_known_person(title) or any(True for _ in _possible_names(title)))


def _mentions_a_known_person(title: str) -> bool:
    if _KNOWN_LEADER.search(title):
        return True
    registry = _load_verified_register()
    for word in title.split():
        label = word.strip(".,!?")
        if label and label[0].isupper():
            alias = registry.get(label.casefold())
            if alias and alias["kind"] == "person":
                return True
    # Case-insensitive multiword aliases, including punctuation and rewrites.
    words = _fold_ascii(title).split()
    for start in range(len(words)):
        for size in range(2, min(6, len(words) - start) + 1):
            entry = registry.get(" ".join(words[start:start + size]))
            if entry and entry["kind"] == "person":
                return True
    return False


def _possible_names(title: str) -> Iterator[str]:
    for match in _NAME_SPAN.finditer(title):
        tokens = match[0].split()
        while len(tokens) >= 2 and tokens[0].lower().rstrip(".") in _NAME_PREFIXES:
            prefix = tokens.pop(0)
            if tokens[0] == prefix:  # "Will Will Smith …"
                break
        if title[:match.start()].lower().endswith(" in ") and _WEATHER_KEYWORD_RE.search(title):
            continue
        if re.match(r"\s+\d{4}\s+Winner\b", title[match.end():]):
            continue
        if _possible_name(" ".join(tokens), tail=title[match.end():]):
            yield " ".join(tokens)


async def linked_person_market_ids(db, links_by_market: dict[int, Any]) -> set[int]:
    """Resolve #13903 title and option IDs in bulk. Wikidata imports, like
    local people, have kind=person. A Wikidata QID alone proves no such thing.
    """
    from sqlalchemy import select

    from app.models.models import Entity

    by_entity: dict[int, set[int]] = {}
    for market_id, links in links_by_market.items():
        if not isinstance(links, dict):
            continue
        for slot in ("title", "options"):
            ids = links.get(slot)
            if isinstance(ids, list):
                for key in ids:
                    if type(key) is int and 0 < key < 2**31:
                        by_entity.setdefault(key, set()).add(market_id)
    protected: set[int] = set()
    ids = list(by_entity)
    for offset in range(0, len(ids), 5000):
        person_rows = await db.execute(
            select(Entity.id).where(Entity.kind == "person", Entity.id.in_(ids[offset:offset + 5000]))
        )
        for key in person_rows.scalars():
            protected.update(by_entity[key])
    return protected


async def _protected_stock_ids(
    db,
    stock: set[int],
    general: set[int] | frozenset[int] = frozenset(),
    grouped: set[int] | frozenset[int] = frozenset(),
) -> tuple[set[int], set[int]]:
    """Recheck only surviving stock photos and general pictures, including cache hits whose
    public payload has neither the source title nor the entity links. No per-card SQL.

    A stock photo goes when the title holds anything like a name, because it may show a
    stranger. A general picture goes by the policy's own test, or the two would disagree.
    ``grouped`` are the members of a group under a stock photo. Returns the markets that lose
    their own picture, and those whose group loses its photo.
    """
    market_ids = stock | general | grouped
    if not market_ids:
        return set(), set()
    from sqlalchemy import select

    from app.models.models import FuturesMarket
    from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY

    try:
        statement = select(
            FuturesMarket.id,
            FuturesMarket.name,
            FuturesMarket.market_metadata[ENTITY_LINKS_METADATA_KEY],
        ).where(FuturesMarket.id.in_(market_ids))
        rows = (await db.execute(statement)).all()
        links = {mid: stored for mid, _, stored in rows}
        linked = await linked_person_market_ids(db, links) | (market_ids - links.keys())
        named = {mid for mid, title, _ in rows if mid not in linked and _names_somebody(title)}
        # A general picture in this set is judged by the card's own test.
        strict = {mid for mid, title, _ in rows if mid in general - stock and _title_names_a_person(title)}
        return linked | (named & stock) | strict, (linked | named) & grouped
    except Exception:
        logger.warning("Could not verify Discover stock subjects, withholding stock", exc_info=True)
        return market_ids, set(grouped)


def _is_general_picture(url: str | None) -> bool:
    """A registered picture of a topic: a stand-by of its section, the Earth, a concert crowd."""
    return _registered_kind(url) == "topic"


#: "Petro indicted?": one unknown word, and what befalls only a person.
_A_SURNAME_AND_ITS_FATE = re.compile(
    r"^(?:Will\s+)?(?!(?:The|Power|Government|Cabinet|Congress|Prices?|Lights|Nobody|Everyone)\b)[A-Z][\w’'-]+\s+"
    r"(?:out(?=\s*(?:\?|by\b|as\b|before\b|in\s+20|this\b))|(?:be\s+)?(?:indicted|arrested|convicted|sentenced|pardoned|fired|extradited|"
    r"ousted|acquitted|found\s+(?:not\s+)?guilty)|resigns?|steps?\s+down|retires?|testif(?:y|ies)|fights?|dies?|divorces?|"
    r"marr(?:y|ies)|approval)\b",
)


def _names_somebody(name: str | None, category: str | None = None) -> bool:
    return bool(name) and (
        classify_market_visual_subject(name, category).kind == "person"
        or _mentions_person(name)
        or bool(_A_SURNAME_AND_ITS_FATE.search(name))
    )


def person_stock_veto(name: str | None, category: str | None = None) -> bool:
    """Whether a stock search would bring a stranger, or letter blocks that spell WHEN.

    The task that fetches stock photos asks this, so what stock cannot show belongs here too.
    """
    return _names_somebody(name, category) or bool(_STOCK_CANNOT_SHOW.search(name or ""))


def should_skip_pexels_enrichment(name: str | None, category: str | None = None) -> bool:
    """Return True when a market must NEVER receive a Pexels stock photo."""
    subj = classify_market_visual_subject(name, category, None)
    return subj.kind != "topic" or person_stock_veto(name)


def _logo(url: str) -> dict[str, Any]:
    crest = _url_host_matches(url, "espncdn.com")
    return {
        "image_url": url,
        "image_width": 500 if crest else 320,
        "image_height": 500 if crest else 213,
        "image_presentation": "logo",
        "image_monogram": None,
    }


def _club_or_side_logo(
    name: str | None, category: str | None, leader: str | None
) -> dict[str, Any] | None:
    """The one club or national side this card is about, in the sport it is played in."""
    path = club_logo_path(_CLUBS_BY_CONTEST, name, category, leader)
    if path:
        return _logo(f"https://a.espncdn.com/i/teamlogos/{path}.png")
    code = option_country(leader, name, category) if leader else None
    return _logo(f"https://flagcdn.com/w320/{code}.png") if code else None


#: The register by address, to tell what an earlier pass chose, beside the register it was made from.
_REGISTER_BY_URL: list[tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]] = []


def _registered(url: str | None) -> dict[str, str] | None:
    register = _load_verified_register()
    if not _REGISTER_BY_URL or _REGISTER_BY_URL[0][0] is not register:
        _REGISTER_BY_URL[:] = [(register, {entry["url"]: entry for entry in reversed(register.values())})]
    return _REGISTER_BY_URL[0][1].get(url) if url else None


def _registered_kind(url: str | None) -> str | None:
    """What a registered picture shows: "person", "organization", "topic" and so on."""
    entry = _registered(url)
    return entry["kind"] if entry else None


_ESPN_LOGO_PATH_RE = re.compile(r"/teamlogos/([a-z-]+/500/[^/?#]+)\.png")


def _chosen_from_a_name(url: str | None) -> bool:
    """A flag, a crest or registered art of somebody: picked by reading the card's names.

    An earlier pass read the names of an earlier leader, so each pass picks it again.
    """
    if not url:
        return False
    if _url_host_matches(url, "flagcdn.com"):
        return True
    logo = _ESPN_LOGO_PATH_RE.search(url) if _url_host_matches(url, "espncdn.com") else None
    return bool(logo and logo[1] in _CLUBS_BY_CONTEST.paths) or _registered_kind(url) not in {None, "topic"}


def resolve_discover_market_image(
    *,
    name: str | None,
    category: str | None = None,
    top_outcomes: list[dict[str, Any]] | None = None,
    image_url: str | None = None,
    image_width: int | None = None,
    image_height: int | None = None,
    allow_domain_fallback: bool = False,
    has_person_link: bool = False,
) -> dict[str, Any]:
    """Return resolved `{image_url, image_width, image_height, image_presentation, image_monogram, image_credit}`."""
    category = _CLUBS_BY_CONTEST.its_section(name, category, _first_meaningful_outcome_name(top_outcomes))
    pick = partial(
        _pick_discover_market_image,
        name=name,
        category=category,
        top_outcomes=top_outcomes,
        allow_domain_fallback=allow_domain_fallback,
        has_person_link=has_person_link,
    )
    # A general picture left by an earlier pass gives way to what this pass would show, or to
    # none. Only `_player_over_cached_backdrop` may put a player in its place (#13551), and a
    # crest waits for a card with no picture, because somebody may have chosen this one.
    picked = None
    if allow_domain_fallback and image_url and _registered_kind(normalize_archive_image_url(image_url)) == "topic":
        fresh = pick(image_url=None)
        crest = _url_host_matches(fresh["image_url"] or "", "espncdn.com")
        if not crest and _registered_kind(fresh["image_url"]) != "person":
            picked = fresh
    picked = picked or pick(image_url=image_url, image_width=image_width, image_height=image_height)
    # Art that comes from a name is chosen again each time. The same picture keeps its measured size.
    if image_width and image_height and image_url and picked["image_url"] == normalize_archive_image_url(image_url):
        picked |= {"image_width": image_width, "image_height": image_height}
    return picked


def _pick_discover_market_image(
    *,
    name: str | None,
    category: str | None = None,
    top_outcomes: list[dict[str, Any]] | None = None,
    image_url: str | None = None,
    image_width: int | None = None,
    image_height: int | None = None,
    allow_domain_fallback: bool = False,
    has_person_link: bool = False,
) -> dict[str, Any]:
    title = name
    name = asked_about(the_work_ahead(title, _first_meaningful_outcome_name(top_outcomes))) if title else title
    if _ANSWERS_ARE_WORDS.search(title or ""):
        top_outcomes = None
    subject = classify_market_visual_subject(name, category, top_outcomes)
    existing = normalize_archive_image_url((image_url or "").strip() or None)
    existing, image_width, image_height = sanitize_market_image_fields(
        existing, image_width, image_height, name
    )

    person = has_person_link or subject.kind == "person" or (
        subject.kind == "topic" and _mentions_person(name)
    )
    # Stock shows a stranger beside any name in the title, asked about or not.
    if (person or subject.kind != "topic" or person_stock_veto(title)) and is_stock_photo_url(existing):
        existing = None
    if person and _is_general_picture(existing):
        existing = None
    leader = _first_meaningful_outcome_name(top_outcomes)
    logo_path = _ESPN_LOGO_PATH_RE.search(existing or "")
    foreign_logo = bool(logo_path and not logo_fits(logo_path[1], name, category))
    if foreign_logo or (allow_domain_fallback and _chosen_from_a_name(existing)):
        existing = None

    # A cached registered portrait has to pass the same name check on replay.
    # Otherwise a previous leader or a shorter family name can bypass it.
    cached = _load_verified_register().get(f"portrait:{existing}") if existing else None
    fallback_presentation = "photo"
    if cached and _is_player_headshot(existing):
        # A field can change leaders to a surname, a bucket or a team.
        # Re-select the portrait and its credit from the current field below.
        existing = None
    elif cached:
        # TMDB serves both portraits and stills. Preserve the registered
        # crop only when today's subject resolves to this same portrait.
        match = _lookup_verified_entry(name, subject, top_outcomes, category=category)
        if match and match["url"] == existing:
            if match["kind"] == "person" and match["presentation"] == "portrait":
                fallback_presentation = "portrait"
        elif (
            _named_person(subject, name)
            or _PERSON_SUFFIX.search(name or "")
            or subject.label.endswith(("'s", "’s"))
        ):
            existing = None

    # 1. Keep existing real non-stock art if valid for this subject
    if existing and not is_pexels_url(existing):
        if (
            subject.kind == "song"
            and is_tmdb_url(existing)
            and existing not in _VERIFIED_TMDB_MUSIC_AWARD_URLS
        ):
            existing = None
        else:
            pres = _presentation_for_url(existing, fallback_presentation)
            credit = (
                "TMDB"
                if is_tmdb_url(existing)
                else "TVMaze (CC BY-SA 4.0)"
                if _url_host_matches(existing, "tvmaze.com")
                else "Cover Art Archive"
                if _url_host_matches(existing, "coverartarchive.org", "archive.org")
                else None
            )
            return {
                "image_url": existing,
                "image_width": image_width,
                "image_height": image_height,
                "image_presentation": pres,
                "image_monogram": None,
                **({"image_credit": credit} if credit else {}),
            }

    # 2. The club or national side, read inside its own sport and league
    cat_low = (category or "").strip().lower()
    title_str = name or ""
    played = cat_low in _SPORTS_IMAGE_CATEGORIES or not cat_low or bool(read_contest(name, category).sport)
    # "Will Ohio State win" is shaped like "Will Jane Roe win".
    a_club = bool(_CLUBS_BY_CONTEST.of_option(subject.label, read_contest(name, category))[1])
    may_wear_a_crest = subject.kind == "team" or (allow_domain_fallback and played and (subject.kind != "person" or a_club))
    logo = _club_or_side_logo(name, category, leader) if may_wear_a_crest else None

    # 2a. Check verified entity/landmark register. "Super Bowl LXI: Will the Bills win?" is the
    # Bills' card, so a crest comes before the register's picture of the stadium.
    verified = _lookup_verified_entry(name, subject, top_outcomes, category=category)
    if verified and not (logo and verified["kind"] == "topic") and not (
        is_music_market_ineligible_for_tmdb(name)
        and is_tmdb_url(verified.get("url"))
        and verified.get("url") not in _VERIFIED_TMDB_MUSIC_AWARD_URLS
    ):
        return _entry_to_resolved_dict(verified)

    # 2b. A company's own mark, when the company is the subject and not a bidder's target.
    company = company_key(name, category, leader)
    if company and (entry := _load_verified_register().get(f"key:{company}")):
        return _entry_to_resolved_dict(entry)

    if logo:
        return logo

    # 4. Art of the topic itself (#12825): a country's flag, a ceremony's trophy, or a general
    # picture (marked `image_presentation: "backdrop"`, which claims no credit for the market).
    flag: str | None = None
    fallback_match: tuple[dict[str, str], bool] | None = None
    if allow_domain_fallback:
        abroad = (
            cat_low in {"politics", "geopolitics", "world"}
            or (
                not cat_low
                and bool(
                    _POLITICS_KEYWORD_RE.search(title_str)
                    or _GEOPOLITICS_KEYWORD_RE.search(title_str)
                    or _PERSON_ELECTION_OR_ROLE_RE.search(title_str)
                )
            )
        ) and not _ECONOMICS_KEYWORD_RE.search(title_str)
        money = cat_low in {"economics", "finance", "business"}
        bank = central_bank(name, leader, _DISCOVER_COUNTRY_ISO)
        # A venue files "China Annual GDP Growth" under geopolitics as readily as under money.
        economy = (money or cat_low in {"politics", "geopolitics", "world"}) and bool(
            (money and bank is not None) or _NATIONAL_ECONOMY.search(title_str)
        )
        if leader and not played:
            # "Next country on the Moon": the leader has the big number, so it is the leader's flag.
            flag = option_country(leader, None, None)
        if flag is None and money:
            flag = exchange_country(name)
        if flag is None and (abroad or economy) and not _WEATHER_KEYWORD_RE.search(title_str):
            flag = title_country(name, _DISCOVER_COUNTRY_ISO) if bank is None else bank if bank != "eu" else None
            if flag == "us" and (economy or cat_low == "politics" or is_about_a_seat_in_congress(name)):
                flag = None  # Washington has pictures of its own below.
        # A person in the title has their own picture or none. Somebody in the field, or a
        # link to one, leaves a contest what it is.
        sides = (played or cat_low == "esports") and is_a_pairing(title)
        named = _title_names_a_person(title)
        contest = sides or is_about_a_team(name, read_contest(name, category).sport) or not named and (
            not has_person_link or bool(_ASKS_FOR_SOMEBODY.search(title_str) and not _ABOUT_ONE_NAME.search(title_str))
        )
        if contest or _AWARDS_CEREMONY_RE.search(_AWARD_OR_PERSON.sub(" ", title_str)):
            fallback_match = _lookup_domain_fallback_entry(name, category, subject, bank)

    # 4b. For general non-entity topic markets ONLY, keep non-blocked Pexels photos
    if (
        existing
        and not flag
        and subject.kind == "topic"
        and is_pexels_url(existing)
        and not is_blocked_pexels_photo(existing)
    ):
        return {
            "image_url": existing,
            "image_width": image_width,
            "image_height": image_height,
            "image_presentation": "photo",
            "image_monogram": None,
        }

    if flag:
        return _logo(f"https://flagcdn.com/w320/{flag}.png")
    if fallback_match and fallback_match[1]:  # dedicated ceremony art
        return _entry_to_resolved_dict(fallback_match[0])
    if fallback_match:
        fallback_entry = fallback_match[0]
        url = normalize_archive_image_url(fallback_entry["url"]) or fallback_entry["url"]
        return {
            "image_url": url,
            "image_width": None,
            "image_height": None,
            # A flag is shown whole, like every other flag.
            "image_presentation": "logo" if fallback_entry["presentation"] == "logo" else "backdrop",
            "image_monogram": None,
        }

    # Keep the suffix for identity, but use the family name for the initial.
    initials = subject.initials
    parts = subject.label.split()
    if subject.kind == "person" and len(parts) >= 3 and _PERSON_SUFFIX.fullmatch(parts[-1].rstrip(".")):
        initials = compute_initials(" ".join(parts[:-1]).rstrip(","), ticker_ok=False)
    return {
        "image_url": None,
        "image_width": None,
        "image_height": None,
        "image_presentation": None,
        "image_monogram": {
            "initials": initials,
            "label": subject.label,
            "kind": subject.kind,
            "bg_hex": subject.bg_hex,
            "accent_hex": subject.accent_hex,
        },
    }


def _normalize_golf_tournament_base_name(name: str | None) -> str:
    raw = (name or "").strip()
    raw = re.sub(
        r"\s+(?:driven|presented|sponsored)\s+by\s+.+$",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    raw = re.sub(r"\s+at\s+[A-Z].+$", "", raw)
    return _fold_ascii(raw)


def dedup_discover_tournament_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse twin golf tournament feed items (e.g. 'The ANNIKA driven by Gainbridge at Pelican' + 'The ANNIKA')."""
    if len(items) <= 1:
        return items
    kept: list[dict[str, Any]] = []
    by_sig: dict[str, int] = {}

    for item in items:
        if not isinstance(item, dict) or item.get("type") != "tournament":
            kept.append(item)
            continue
        data = item.get("data") or {}
        raw_name = str(data.get("name") or "").strip().lower()
        base_name = _normalize_golf_tournament_base_name(data.get("name"))
        if not base_name:
            kept.append(item)
            continue

        existing_idx = by_sig.get(base_name)
        if existing_idx is None:
            idx = len(kept)
            kept.append(item)
            by_sig[base_name] = idx
            continue

        prev = kept[existing_idx]
        prev_data = prev.get("data") or {}
        prev_raw_name = str(prev_data.get("name") or "").strip().lower()
        # Only collapse sponsor/venue suffix twins whose raw names differ
        # (e.g. 'The ANNIKA driven by Gainbridge at Pelican' + 'The ANNIKA').
        if raw_name == prev_raw_name:
            kept.append(item)
            continue
        # Prefer the entry with more sources or fuller sponsor/venue metadata, and merge blended market IDs
        prev_richness = (
            int(prev_data.get("source_count") or 0),
            1 if prev_data.get("venue") else 0,
            len(str(prev_data.get("name") or "")),
        )
        curr_richness = (
            int(data.get("source_count") or 0),
            1 if data.get("venue") else 0,
            len(str(data.get("name") or "")),
        )
        winner = dict(item if curr_richness > prev_richness else prev)
        if "_blended_market_ids" in prev or "_blended_market_ids" in item:
            winner["_blended_market_ids"] = frozenset(
                prev.get("_blended_market_ids") or ()
            ) | frozenset(item.get("_blended_market_ids") or ())
        winner["score"] = max(float(prev.get("score") or 0), float(item.get("score") or 0))
        kept[existing_idx] = winner
    return kept


def resolve_tournament_discover_image(data: dict[str, Any]) -> dict[str, Any]:
    """Attach the leading golfer's verified portrait, or a golf course, to a Discover tournament `data` dict."""
    out = dict(data)
    golfers = out.get("golfers") or []
    leader_name = (
        str(out.get("champion") or "").strip()
        or (str(golfers[0].get("name") or "").strip() if golfers and isinstance(golfers[0], dict) else "")
    )
    resolved = resolve_discover_market_image(
        name=leader_name or out.get("name"),
        category="golf",
        top_outcomes=[{"name": leader_name}] if leader_name else None,
        image_url=out.get("image_url"),
        allow_domain_fallback=not bool(leader_name),
        has_person_link=bool(leader_name),
    )
    if leader_name and resolved.get("image_url") is None:
        # No verified portrait: the card is about the tournament, so a course stands there (227: A).
        course = resolve_discover_market_image(name="Golf tournament winner", category="golf", allow_domain_fallback=True)
        if course.get("image_url"):
            resolved = course
    if leader_name and resolved.get("image_url") is None:
        bg, acc = ("#14532d", "#16a34a")
        resolved["image_monogram"] = {
            "initials": compute_initials(leader_name, ticker_ok=False),
            "label": leader_name,
            "kind": "person",
            "bg_hex": bg,
            "accent_hex": acc,
        }
    out["image_url"] = resolved["image_url"]
    out["image_presentation"] = resolved["image_presentation"]
    out["image_monogram"] = resolved["image_monogram"]
    for meta_key in ("image_credit", "image_author", "image_license", "image_source_page"):
        if resolved.get(meta_key):
            out[meta_key] = resolved[meta_key]
        elif out["image_url"] != data.get("image_url"):
            out.pop(meta_key, None)
    return out


def resolve_concept_discover_image(data: dict[str, Any]) -> dict[str, Any]:
    """Attach verified fighter/leader portrait or domain art to a Discover concept `data` dict."""
    out = dict(data)
    leader_obj = out.get("leader") if isinstance(out.get("leader"), dict) else None
    bout = out.get("headline_bout") if isinstance(out.get("headline_bout"), dict) else None
    sides = [
        str(side.get("name") or "").strip()
        for side in ((bout or {}).get("competitors") or [])
        if isinstance(side, dict)
    ] or [str((bout or {}).get(key) or "").strip() for key in ("fighter_a", "fighter_b", "away_team", "home_team")]
    sides = [side for side in sides if side]
    primary_name = (
        str(out.get("winner") or "").strip()
        # The card draws the bout's two names, so a favourite in another bout lends no face, and
        # neither does one side of a tie.
        or ("" if len(sides) > 1 else str((leader_obj or {}).get("name") or "").strip())
        or (sides[0] if len(sides) == 1 else "")
        or str(out.get("name") or "").strip()
    )
    resolved = resolve_discover_market_image(
        name=out.get("name"),
        category="mma" if "ufc" in str(out.get("domain") or "").lower() else str(out.get("domain") or ""),
        top_outcomes=[{"name": primary_name}] if primary_name else None,
        image_url=out.get("image_url"),
        has_person_link=_mentions_person(primary_name),
        allow_domain_fallback=True,
    )
    out["image_url"] = resolved["image_url"]
    out["image_presentation"] = resolved["image_presentation"]
    out["image_monogram"] = resolved["image_monogram"]
    for meta_key in ("image_credit", "image_author", "image_license", "image_source_page"):
        if resolved.get(meta_key):
            out[meta_key] = resolved[meta_key]
        elif out["image_url"] != data.get("image_url"):
            out.pop(meta_key, None)
    return out


_DEDICATED_BUNDLE_STORY_ALIASES: frozenset[str] = frozenset(
    {
        "story:grammys",
        "story:oscars",
        "story:emmys",
        "story:golden_globes",
        "story:ipo_markets",
        "grammys",
        "oscars",
        "emmys",
        "golden globes",
        "ipos",
    }
)


_NEXT_TEAM = re.compile(r"(.+) Next Team")
_PLAYER_TOTALS = {
    ("hockey", ": Regular Season Goals"): re.compile(r"[1-9][0-9]*\+ goals"),
    ("hockey", ": Regular Season Points"): re.compile(r"[1-9][0-9]*\+ Points"),
    ("football", " Career Regular Season Passing Yards"): re.compile(
        r"[1-9][0-9]{0,2}(?:,[0-9]{3})+\+ passing yards"
    ),
}


def _field_player(data: dict[str, Any], sport: str) -> str | None:
    """Only a destination or a numeric threshold can stand below the named player."""
    title = data.get("name")
    outcomes = data.get("top_outcomes")
    if (
        not isinstance(title, str)
        or not isinstance(outcomes, list)
        or not outcomes
        or not all(isinstance(o, dict) and isinstance(o.get("name"), str) for o in outcomes)
    ):
        return None
    labels = [o["name"] for o in outcomes]
    if data.get("mutually_exclusive") is True:
        match = _NEXT_TEAM.fullmatch(title)
        if not match or sport not in ("basketball", "football"):
            return None
        # Share the exact venue city labels, including the LA and New York suffixes.
        from app.utils.discover_football_wins import _CLUBS
        from app.utils.discover_season_totals import _NBA

        if sport == "basketball":
            # The feed expands both LA abbreviations before image selection.
            teams = {*_NBA.values(), "Los Angeles Clippers", "Los Angeles Lakers"}
        else:
            teams = {city for city, _ in _CLUBS.values()}
        if all(label in teams or label == "Retires / No Team" for label in labels):
            return match[1]
    elif data.get("mutually_exclusive") is False:
        for (category, suffix), rung in _PLAYER_TOTALS.items():
            if (
                sport == category
                and title.endswith(suffix)
                and all(rung.fullmatch(s) for s in labels)
            ):
                return title.removesuffix(suffix)
    return None


def _named_field_portrait(data: dict[str, Any]) -> dict[str, Any] | None:
    """For a single Kalshi field, the title names the player whose future is priced."""
    sport = data.get("llm_sport_category")
    if (
        data.get("source") != "kalshi"
        or type(data.get("source_count")) is not int
        or data.get("source_count") != 1
        or data.get("sources") != ["kalshi"]
        or data.get("market_type") != "field"
        or data.get("status") != "open"
        or data.get("resolved")
        or data.get("winner")
        or sport not in ("basketball", "football", "hockey")
    ):
        return None
    name = _field_player(data, sport)
    if not name:
        return None
    league = {"basketball": "nba", "football": "nfl", "hockey": "nhl"}[sport]
    reg = _load_verified_register()
    # Older NBA records (including Towns) predate player_sport. Require
    # the league key, full verified subject and matching ESPN ID even then.
    alias = _fold_ascii(name)
    player = reg.get(alias)
    if (
        not player
        or reg.get("key:" + alias.replace(" ", "-") + "-" + league) is not player
        or player.get("kind") != "person"
        or player.get("presentation") != "portrait"
        or player.get("player_sport", "basketball") != sport
        or player.get("verified_subject") != f"{name}, {league.upper()} player"
        or player.get("credit") != "ESPN " + league.upper()
    ):
        return None
    page = re.fullmatch(
        rf"https://www\.espn\.com/{league}/player/_/id/([1-9][0-9]*)",
        player.get("source_page") or "",
    )
    if (
        not page
        or player.get("url")
        != f"https://a.espncdn.com/i/headshots/{league}/players/full/{page[1]}.png"
        or reg.get("portrait:" + player["url"]) is not player
    ):
        return None

    # Treat cached headshots as replaceable, as in resolve_discover_market_image.
    # Preserve real artwork and credits. Only reclaim the exact generic sport image.
    url = data.get("image_url")
    if (
        url
        and not is_pexels_url(url)
        and not (_is_player_headshot(url) and reg.get("portrait:" + url))
    ):
        backdrop = reg.get(_fold_ascii(_DISCOVER_DOMAIN_FALLBACK_ALIASES[sport]))
        if (
            not backdrop
            or url != backdrop["url"]
            or data.get("image_presentation") not in ("photo", "backdrop")
            or any(
                data.get(k)
                for k in ("image_credit", "image_author", "image_license", "image_source_page")
            )
        ):
            return None
    return _entry_to_resolved_dict(player)


def _player_over_cached_backdrop(data: dict[str, Any], category: str | None) -> dict[str, Any] | None:
    """A prior feed pass can leave the sport's generic picture on a newly identified player."""
    # A second pass can label the same fallback URL as a photo. Never displace
    # a credited picture or infer that another picture from this host is generic.
    if data.get("image_presentation") not in ("backdrop", "photo") or not data.get("image_url"):
        return None
    sport = (category or "").strip().lower()
    if sport not in {"football", "basketball", "hockey"}:
        return None
    if any(data.get(k) for k in ("image_credit", "image_author", "image_license", "image_source_page")):
        return None
    name, outcomes = data.get("name"), data.get("top_outcomes")
    subject = classify_market_visual_subject(name, category, outcomes)
    # The Heisman's general picture is not the one football stands on. Both are this card's own.
    general = _lookup_domain_fallback_entry(name, category, subject)
    if not general or data["image_url"] != (normalize_archive_image_url(general[0]["url"]) or general[0]["url"]):
        return None
    player = _lookup_verified_entry(name, subject, outcomes, category=category, exact_only=True)
    if (
        player
        and player.get("player_sport") == sport
        and player["presentation"] == "portrait"
        and _is_player_headshot(player["url"])
    ):
        return _entry_to_resolved_dict(player)
    return None


_GAME_SECTIONS = {
    "americanfootball": "football", "basketball": "basketball", "baseball": "baseball",
    "icehockey": "hockey", "soccer": "soccer",
}  # fmt: skip


def _section_of_a_game(data: dict[str, Any]) -> str | None:
    """A game carries its feed's key ("soccer_epl") where a market carries a section."""
    return _GAME_SECTIONS.get(str(data.get("sport") or "").lower().partition("_")[0])


def _section_of(member: dict[str, Any]) -> str | None:
    section = member.get("llm_sport_category") or member.get("category") or _section_of_a_game(member)
    return str(section).strip().lower() if section else None


def _what_the_title_names(title: str, sections: Iterable[str | None]) -> dict[str, Any] | None:
    """For a mixed group: "Oil" and "AI" name a picture in a section of one member. "Right now" names none."""
    for section in sections:
        named = resolve_discover_market_image(name=title, category=section, allow_domain_fallback=True)
        anything = resolve_discover_market_image(name="Is it?", category=section, allow_domain_fallback=True)
        # Sports, music and politics have a picture for every title.
        for_every_title = named["image_url"] == anything["image_url"]
        if named["image_url"] and (not for_every_title or (section == "politics" and names_washington(title))):
            return named
    return None


def _title_with_its_league(title: str, section: str | None, members: list[dict[str, Any]]) -> str:
    """ "Dallas: next 3 games" is the Cowboys' card, unless the games' own key says UFL.

    One game in a page-wide group lends the group nothing, so a mixed section adds no league.
    A key we cannot read takes the side away, or its games would wear the big league's crest.
    So do two leagues, except in soccer, where one club plays in several contests.
    """
    keys = {str(member.get("sport") or "").lower().removesuffix("_preseason") for member in members}
    leagues = {key.partition("_")[2].replace("_", " ") for key in keys} - {""}
    league = next(iter(leagues)) if len(leagues) == 1 else None
    if leagues and section != "soccer" and not (league and read_contest(f"({league})", section).league):
        return title.partition(":")[2]
    return f"{title} ({league})" if league and section else title


def _shows_one_subject(data: dict[str, Any]) -> bool:
    """A crest, flag, face, poster or cover, as against a picture of a topic."""
    url = data.get("image_url")
    if data.get("image_presentation") in {"logo", "portrait", "cover"} or _chosen_from_a_name(url):
        return True
    return is_tmdb_url(url)


def sanitize_discover_feed_item(
    item: dict[str, Any],
    *,
    protected: frozenset[int] | set[int] = frozenset(),
    withhold_stock: bool = False,
    strangers: bool = False,
) -> dict[str, Any]:
    """Return a shallow-copied feed item with Discover image policy applied.

    ``strangers``: a group's own stock photo would stand beside a name of one of its members.
    """
    if not isinstance(item, dict):
        return item
    kind = item.get("type")
    raw_data = item.get("data")
    if not isinstance(raw_data, dict):
        return item

    if kind == "futures":
        if not (
            raw_data.get("name")
            or raw_data.get("image_url")
            or raw_data.get("top_outcomes")
        ):
            return item
        category = raw_data.get("llm_sport_category") or raw_data.get("category")
        raw_name = item.get("_raw_market_name")
        renamed = raw_name != raw_data.get("name")
        stored_stock = is_stock_photo_url(raw_data.get("image_url"))
        resolved = (
            _named_field_portrait(raw_data)
            or _player_over_cached_backdrop(raw_data, category)
            or resolve_discover_market_image(
                name=raw_data.get("name"),
                has_person_link=withhold_stock or raw_data.get("id") in protected or (
                    renamed and _title_names_a_person(raw_name)
                ),
                category=category,
                top_outcomes=raw_data.get("top_outcomes"),
                # Stock asks less of a name: the market's own title may hold one that the card's lost.
                image_url=None if renamed and stored_stock and person_stock_veto(raw_name) else raw_data.get("image_url"),
                image_width=raw_data.get("image_width"),
                image_height=raw_data.get("image_height"),
                allow_domain_fallback=True,
            )
        )
        new_data = {**raw_data, **resolved}
        if (
            resolved["image_url"] != raw_data.get("image_url")
            or (_is_player_headshot(resolved["image_url"]) and resolved.get("image_source_page"))
        ):
            for credit in ("image_credit", "image_author", "image_license", "image_source_page"):
                if credit not in resolved:
                    new_data.pop(credit, None)
        return {**item, "data": new_data}

    if kind == "tournament":
        if not (
            raw_data.get("name")
            or raw_data.get("champion")
            or raw_data.get("golfers")
            or raw_data.get("image_url")
        ):
            return item
        return {**item, "data": resolve_tournament_discover_image(raw_data)}

    if kind == "concept":
        if not (
            raw_data.get("name")
            or raw_data.get("winner")
            or raw_data.get("leader")
            or raw_data.get("headline_bout")
            or raw_data.get("image_url")
        ):
            return item
        return {**item, "data": resolve_concept_discover_image(raw_data)}

    if kind == "bundle":
        if not (
            raw_data.get("title")
            or raw_data.get("items")
            or raw_data.get("roundup")
            or raw_data.get("image_url")
        ):
            return item
        # A member can be rendered as the banner even if its own title is
        # anonymous. Carry the bundle's veto down without guessing an identity.
        title_str = str(raw_data.get("title") or "").strip()
        shared_title = str(raw_data.get("shared_question") or "")
        named = withhold_stock or _names_somebody(title_str) or _names_somebody(shared_title)
        sub_items = [
            sanitize_discover_feed_item(sub, protected=protected, withhold_stock=named)
            for sub in (raw_data.get("items") or [])
        ]
        # Machinery groupings can explicitly suppress card photography (e.g. map-only
        # weather sets or named-couple sets without a verified photo of the named pair)
        # so neither generic domain fallbacks nor member stock photos leak onto the card.
        roundup_meta = raw_data.get("roundup") if isinstance(raw_data.get("roundup"), dict) else None
        mc_meta = roundup_meta.get("machinery_card") if isinstance(roundup_meta, dict) else None
        explicit_mc_image = (
            filter_refused_image_url(mc_meta.get("image_url"))
            if isinstance(mc_meta, dict)
            else None
        )
        veto = named or any(
            isinstance(sub, dict) and (sub.get("data") or {}).get("id") in protected
            for sub in sub_items
        )
        if (veto or strangers) and is_stock_photo_url(explicit_mc_image):
            explicit_mc_image = None
            mc_meta = {**mc_meta, "image_url": None, "image_credit": None, "image_author": None,
                       "image_license": None, "image_source_page": None}
            raw_data = {**raw_data, "roundup": {**roundup_meta, "machinery_card": mc_meta}}
        explicit_mc_credit = (
            str(mc_meta.get("image_credit") or "").strip() or None
            if isinstance(mc_meta, dict) and explicit_mc_image
            else None
        )
        explicit_mc_author = (
            str(mc_meta.get("image_author") or "").strip() or None
            if isinstance(mc_meta, dict) and explicit_mc_image
            else None
        )
        explicit_mc_license = (
            str(mc_meta.get("image_license") or "").strip() or None
            if isinstance(mc_meta, dict) and explicit_mc_image
            else None
        )
        explicit_mc_source_page = (
            str(mc_meta.get("image_source_page") or "").strip() or None
            if isinstance(mc_meta, dict) and explicit_mc_image
            else None
        )
        if isinstance(mc_meta, dict) and mc_meta.get("suppress_card_photo") is True:
            cleared_sub_items = []
            for sub in sub_items:
                if isinstance(sub, dict) and isinstance(sub.get("data"), dict):
                    cleared_sub_items.append(
                        {
                            **sub,
                            "data": {
                                **sub["data"],
                                "image_url": None,
                                "image_presentation": None,
                                "image_monogram": None,
                                "image_credit": None,
                                "image_author": None,
                                "image_license": None,
                                "image_source_page": None,
                            },
                        }
                    )
                else:
                    cleared_sub_items.append(sub)
            return {
                **item,
                "data": {
                    **raw_data,
                    "items": cleared_sub_items,
                    "image_url": explicit_mc_image,
                    "image_presentation": "photo" if explicit_mc_image else None,
                    "image_monogram": None,
                    "image_credit": explicit_mc_credit,
                    "image_author": explicit_mc_author,
                    "image_license": explicit_mc_license,
                    "image_source_page": explicit_mc_source_page,
                },
            }
        # Resolve bundle-level representative art for non-roundup / audit consumers
        # (`RoundupCard.tsx` deliberately renders text + bars only per Oct 6 R4).
        bundle_img: str | None = None
        bundle_pres: str | None = None
        bundle_mono: dict[str, Any] | None = None
        bundle_credit: str | None = None
        bundle_author: str | None = None
        bundle_license: str | None = None
        bundle_source_page: str | None = None

        # 1. Dedicated ceremony / story banner (e.g. TMDB widescreen trophy art for Grammys, Oscars, Emmys, Golden Globes)
        reg = _load_verified_register()
        story_key_raw = str(raw_data.get("story_key") or "").strip().lower()
        for story_probe in (story_key_raw, title_str.lower()):
            if story_probe in _DEDICATED_BUNDLE_STORY_ALIASES:
                story_entry = reg.get(_fold_ascii(story_probe))
                if story_entry:
                    bundle_img = normalize_archive_image_url(story_entry["url"]) or story_entry["url"]
                    bundle_pres = story_entry["presentation"]
                    bundle_credit = story_entry.get("credit") or None
                    bundle_author = story_entry.get("author") or None
                    bundle_license = story_entry.get("license") or None
                    bundle_source_page = story_entry.get("source_page") or None
                    break

        # 2. A group is about its title. One member's crest, flag or face speaks for the group
        # only when every member shares it: Israel's flag is not the Middle East (#14080).
        members = [sub["data"] for sub in sub_items if isinstance(sub, dict) and isinstance(sub.get("data"), dict)]
        sections = sorted({_section_of(member) for member in members}, key=str)
        mixed = len(sections) > 1
        section = None if mixed or not sections else sections[0]  # a mixed group has no section
        banner: dict[str, Any] | None = None
        if explicit_mc_image:
            # Somebody chose this picture for this card. No rule here knows better.
            banner = {
                "image_url": explicit_mc_image,
                "image_presentation": "photo",
                "image_credit": explicit_mc_credit,
                "image_author": explicit_mc_author,
                "image_license": explicit_mc_license,
                "image_source_page": explicit_mc_source_page,
            }
        elif not bundle_img:
            shared = {member.get("image_url") for member in members}
            # Handle subject_sequence like "Boston Celtics: next 3 games"
            title_read = _title_with_its_league(title_str, section, members)
            subject_part = title_read.split(":", 1)[0].strip()
            def withheld(url: str | None) -> bool:
                """Somebody here has no picture, so nothing may look like one of them."""
                return strangers and is_stock_photo_url(url) or veto and (is_stock_photo_url(url) or _is_general_picture(url))

            if len(shared) == 1 and None not in shared and not withheld(members[0]["image_url"]):
                banner = members[0]
            elif logo := _club_or_side_logo(title_read, section, subject_part):
                crest = _url_host_matches(logo["image_url"], "espncdn.com")
                banner = {**logo, **({"image_credit": "ESPN CDN official crest"} if crest else {})}
            else:
                own = resolve_discover_market_image(
                    name=title_read,
                    has_person_link=withhold_stock or _title_names_a_person(shared_title),
                    category=section,
                    # An earlier pass may have taken it from the member that lost it now.
                    image_url=None if withheld(raw_data.get("image_url")) else raw_data.get("image_url"),
                    allow_domain_fallback=True,
                )
                if mixed and not own.get("image_url"):
                    own = _what_the_title_names(title_read, sections) or own
                # A member's picture of a topic claims nobody, so it may stand for the group: in one
                # sport always, and elsewhere when most members wear it. One train is not Washington.
                worn = Counter(member.get("image_url") for member in members)
                general = next(
                    (
                        member
                        for member in members
                        if member.get("image_url")
                        and not _shows_one_subject(member)
                        and not withheld(member["image_url"])
                        and (section in _SPORTS_IMAGE_CATEGORIES or worn[member["image_url"]] * 2 > len(members))
                    ),
                    None,
                )
                # The section's stand-by picture is the vaguest: a pumpjack says "Oil" better.
                standby = _load_verified_register().get(
                    _fold_ascii(_DISCOVER_DOMAIN_FALLBACK_ALIASES.get(section or "", "")), {}
                ).get("url")
                # A stock photo of one member says no more than the stand-by does.
                if own.get("image_url") not in {None, standby} or (
                    own.get("image_url") and general and is_stock_photo_url(general["image_url"])
                ):
                    general = None
                banner = general or own
            entry = _registered(banner.get("image_url"))
            if entry and "CC BY" in entry.get("license", "") and not banner.get("image_author"):
                # A group carries its picture's credit, and this license asks for the author's name.
                named_author = {f"image_{k}": entry[k] for k in ("author", "license", "source_page") if entry.get(k)}
                banner = {**banner, **named_author}
        if banner:
            bundle_img = banner.get("image_url")
            bundle_pres = banner.get("image_presentation")
            bundle_credit = banner.get("image_credit")
            bundle_author = banner.get("image_author")
            bundle_license = banner.get("image_license")
            bundle_source_page = banner.get("image_source_page")
            bundle_mono = banner.get("image_monogram")

        new_data = {
            **raw_data,
            "items": sub_items,
            "image_url": bundle_img,
            "image_presentation": bundle_pres,
            "image_monogram": None if bundle_img else bundle_mono,
            "image_credit": bundle_credit,
            "image_author": bundle_author,
            "image_license": bundle_license,
            "image_source_page": bundle_source_page,
        }
        return {**item, "data": new_data}

    return item


def apply_discover_image_policy_in_place(item: dict[str, Any]) -> None:
    """Mutate a feed item's `data` dict in place to enforce Discover image policy."""
    if not isinstance(item, dict) or not isinstance(item.get("data"), dict):
        return
    sanitized = sanitize_discover_feed_item(item)
    if sanitized is item or sanitized.get("data") is item["data"]:
        return
    if isinstance(sanitized.get("data"), dict):
        item["data"].clear()
        item["data"].update(sanitized["data"])


def sanitize_feed_response_images(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Non-mutatingly apply Discover image truth policy to a `/api/feed` response payload."""
    if not isinstance(payload, dict):
        return payload
    items = payload.get("items")
    if not isinstance(items, list):
        return payload
    deduped = dedup_discover_tournament_items(items)
    return {
        **payload,
        "items": [sanitize_discover_feed_item(it) for it in deduped],
    }


async def guard_feed_stock_images(db, items: list[dict]) -> list[dict]:
    """Limit evidence checks to displayed stock or generic domain photos."""
    stock: set[int] = set()
    general: set[int] = set()
    grouped: set[int] = set()

    def look(item: Any, above: str | None = None) -> set[int]:
        """Sort the markets here by the picture each one wears, and by its group's."""
        data = item.get("data") if isinstance(item, dict) else None
        if not isinstance(data, dict):
            return set()
        url = data.get("image_url")
        own = "stock" if is_stock_photo_url(url) else None
        if not own and not data.get("image_credit") and _is_general_picture(url):
            own = "general"
        if item.get("type") == "bundle":
            return set().union(*(look(sub, own) for sub in data.get("items") or []))
        mid = data.get("id")
        if item.get("type") != "futures" or type(mid) is not int or not (own or above):
            return set()
        if own == "stock":
            stock.add(mid)
        elif own or above == "general":
            general.add(mid)
        if above == "stock":
            grouped.add(mid)
        return {mid}

    ids = [look(item) for item in items]
    protected, strangers = await _protected_stock_ids(db, stock, general, grouped)
    if not protected and not strangers:
        return items
    return [
        sanitize_discover_feed_item(item, protected=protected, strangers=bool(mids & strangers))
        if mids & (protected | strangers)
        else item
        for item, mids in zip(items, ids)
    ]


def _sanitize_ent_node(node: Any, protected: set[int] | frozenset[int] = frozenset()) -> Any:
    if isinstance(node, list):
        return [_sanitize_ent_node(item, protected) for item in node]
    if isinstance(node, dict):
        if "q" in node and "market_id" in node:
            resolved = resolve_discover_market_image(
                name=node.get("q"),
                has_person_link=node["market_id"] in protected,
                category="entertainment",
                top_outcomes=node.get("top_outcomes"),
                image_url=node.get("image_url"),
            )
            return {
                **node,
                "image_url": resolved["image_url"],
                "image_presentation": resolved["image_presentation"],
                "image_monogram": resolved["image_monogram"],
                "image_credit": resolved.get("image_credit"),
                "image_author": resolved.get("image_author"),
                "image_license": resolved.get("image_license"),
                "image_source_page": resolved.get("image_source_page"),
            }
        if "thresholds" in node and "title" in node:
            resolved = resolve_discover_market_image(
                name=f'"{node["title"]}" Rotten Tomatoes score',
                category="entertainment",
                top_outcomes=None,
                image_url=node.get("image_url"),
            )
            return {
                **node,
                "image_url": resolved["image_url"],
                "image_presentation": resolved["image_presentation"],
                "image_monogram": resolved["image_monogram"],
                "image_credit": resolved.get("image_credit"),
            }
        return {k: _sanitize_ent_node(v, protected) for k, v in node.items()}
    return node


def sanitize_entertainment_response_images(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Non-mutatingly apply Discover image truth policy & credits to a cached `/api/entertainment` payload."""
    if not isinstance(payload, dict):
        return payload
    return _sanitize_ent_node(payload)


async def guard_entertainment_stock_images(db, payload: dict) -> dict:
    def stock_ids(node):
        if isinstance(node, list):
            for child in node:
                yield from stock_ids(child)
        elif isinstance(node, dict):
            if "q" in node and type(node.get("market_id")) is int and is_stock_photo_url(node.get("image_url")):
                yield node["market_id"]
            else:
                for child in node.values():
                    yield from stock_ids(child)

    protected, _ = await _protected_stock_ids(db, set(stock_ids(payload)))
    return _sanitize_ent_node(payload, protected) if protected else payload

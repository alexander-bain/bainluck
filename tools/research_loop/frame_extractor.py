"""Deterministic semantic frame extractor for the Bain Luck research loop.

Extracts structured frames (entity, geo anchor with team->metro/state bridge,
macro domain, life domain, predicate family, polarity, salient numbers,
arbitrariness, familiarity, stakes, and heuristic unaided prior) over all
``book_valid=1 AND taste_valid=1`` atoms plus any atoms referenced by
``unified_judgments``.

Preserves any existing LLM-populated rows and merges any cached 8-trait values
stored in ``cached_8_traits_json`` without wiping them. Zero paid API calls.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any, Optional

MODEL_VERSION = "det_frame_v1"

# ---------------------------------------------------------------------------
# Team -> (Canonical Name, geo_anchor, geo_state, league)
# All 32 NFL + 30 NBA + 30 MLB + 32 NHL = 124 North American pro franchises.
# ---------------------------------------------------------------------------

PRO_TEAMS: list[tuple[str, tuple[str, ...], str, str, str]] = [
    # --- NFL (32) ---
    ("Arizona Cardinals", ("arizona cardinals",), "us:az:phoenix", "us:az", "nfl"),
    ("Atlanta Falcons", ("atlanta falcons", "falcons"), "us:ga:atlanta", "us:ga", "nfl"),
    ("Baltimore Ravens", ("baltimore ravens", "ravens"), "us:md:baltimore", "us:md", "nfl"),
    ("Buffalo Bills", ("buffalo bills", "bills"), "us:ny:buffalo", "us:ny", "nfl"),
    ("Carolina Panthers", ("carolina panthers",), "us:nc:charlotte", "us:nc", "nfl"),
    ("Chicago Bears", ("chicago bears",), "us:il:chicago", "us:il", "nfl"),
    ("Cincinnati Bengals", ("cincinnati bengals", "bengals"), "us:oh:cincinnati", "us:oh", "nfl"),
    ("Cleveland Browns", ("cleveland browns", "browns"), "us:oh:cleveland", "us:oh", "nfl"),
    ("Dallas Cowboys", ("dallas cowboys", "cowboys"), "us:tx:dallas", "us:tx", "nfl"),
    ("Denver Broncos", ("denver broncos", "broncos"), "us:co:denver", "us:co", "nfl"),
    ("Detroit Lions", ("detroit lions",), "us:mi:detroit", "us:mi", "nfl"),
    ("Green Bay Packers", ("green bay packers", "packers"), "us:wi:green_bay", "us:wi", "nfl"),
    ("Houston Texans", ("houston texans", "texans"), "us:tx:houston", "us:tx", "nfl"),
    ("Indianapolis Colts", ("indianapolis colts", "colts"), "us:in:indianapolis", "us:in", "nfl"),
    ("Jacksonville Jaguars", ("jacksonville jaguars", "jaguars"), "us:fl:jacksonville", "us:fl", "nfl"),
    ("Kansas City Chiefs", ("kansas city chiefs", "kc chiefs", "chiefs"), "us:mo:kansas_city", "us:mo", "nfl"),
    ("Las Vegas Raiders", ("las vegas raiders", "raiders"), "us:nv:las_vegas", "us:nv", "nfl"),
    ("Los Angeles Chargers", ("los angeles chargers", "la chargers", "chargers"), "us:ca:la", "us:ca", "nfl"),
    ("Los Angeles Rams", ("los angeles rams", "la rams"), "us:ca:la", "us:ca", "nfl"),
    ("Miami Dolphins", ("miami dolphins", "dolphins"), "us:fl:miami", "us:fl", "nfl"),
    ("Minnesota Vikings", ("minnesota vikings", "vikings"), "us:mn:minneapolis", "us:mn", "nfl"),
    ("New England Patriots", ("new england patriots", "patriots"), "us:ma:boston", "us:ma", "nfl"),
    ("New Orleans Saints", ("new orleans saints", "saints"), "us:la:new_orleans", "us:la", "nfl"),
    ("New York Giants", ("new york giants", "ny giants"), "us:ny:nyc", "us:ny", "nfl"),
    ("New York Jets", ("new york jets", "ny jets"), "us:ny:nyc", "us:ny", "nfl"),
    ("Philadelphia Eagles", ("philadelphia eagles", "philly eagles"), "us:pa:philadelphia", "us:pa", "nfl"),
    ("Pittsburgh Steelers", ("pittsburgh steelers", "steelers"), "us:pa:pittsburgh", "us:pa", "nfl"),
    ("San Francisco 49ers", ("san francisco 49ers", "sf 49ers", "49ers", "niners"), "us:ca:sf", "us:ca", "nfl"),
    ("Seattle Seahawks", ("seattle seahawks", "seahawks"), "us:wa:seattle", "us:wa", "nfl"),
    ("Tampa Bay Buccaneers", ("tampa bay buccaneers", "buccaneers", "bucs"), "us:fl:tampa", "us:fl", "nfl"),
    ("Tennessee Titans", ("tennessee titans", "titans"), "us:tn:nashville", "us:tn", "nfl"),
    ("Washington Commanders", ("washington commanders", "commanders"), "us:dc:washington", "us:dc", "nfl"),
    # --- NBA (30) ---
    ("Atlanta Hawks", ("atlanta hawks",), "us:ga:atlanta", "us:ga", "nba"),
    ("Boston Celtics", ("boston celtics", "celtics"), "us:ma:boston", "us:ma", "nba"),
    ("Brooklyn Nets", ("brooklyn nets",), "us:ny:nyc", "us:ny", "nba"),
    ("Charlotte Hornets", ("charlotte hornets", "hornets"), "us:nc:charlotte", "us:nc", "nba"),
    ("Chicago Bulls", ("chicago bulls",), "us:il:chicago", "us:il", "nba"),
    ("Cleveland Cavaliers", ("cleveland cavaliers", "cavaliers", "cavs"), "us:oh:cleveland", "us:oh", "nba"),
    ("Dallas Mavericks", ("dallas mavericks", "mavericks", "mavs"), "us:tx:dallas", "us:tx", "nba"),
    ("Denver Nuggets", ("denver nuggets", "nuggets"), "us:co:denver", "us:co", "nba"),
    ("Detroit Pistons", ("detroit pistons", "pistons"), "us:mi:detroit", "us:mi", "nba"),
    ("Golden State Warriors", ("golden state warriors", "gsw", "warriors"), "us:ca:sf", "us:ca", "nba"),
    ("Houston Rockets", ("houston rockets",), "us:tx:houston", "us:tx", "nba"),
    ("Indiana Pacers", ("indiana pacers", "pacers"), "us:in:indianapolis", "us:in", "nba"),
    ("LA Clippers", ("los angeles clippers", "la clippers", "clippers"), "us:ca:la", "us:ca", "nba"),
    ("Los Angeles Lakers", ("los angeles lakers", "la lakers", "lakers"), "us:ca:la", "us:ca", "nba"),
    ("Memphis Grizzlies", ("memphis grizzlies", "grizzlies"), "us:tn:memphis", "us:tn", "nba"),
    ("Miami Heat", ("miami heat",), "us:fl:miami", "us:fl", "nba"),
    ("Milwaukee Bucks", ("milwaukee bucks",), "us:wi:milwaukee", "us:wi", "nba"),
    ("Minnesota Timberwolves", ("minnesota timberwolves", "timberwolves", "t-wolves"), "us:mn:minneapolis", "us:mn", "nba"),
    ("New Orleans Pelicans", ("new orleans pelicans", "pelicans"), "us:la:new_orleans", "us:la", "nba"),
    ("New York Knicks", ("new york knicks", "ny knicks", "knicks"), "us:ny:nyc", "us:ny", "nba"),
    ("Oklahoma City Thunder", ("oklahoma city thunder", "okc thunder"), "us:ok:oklahoma_city", "us:ok", "nba"),
    ("Orlando Magic", ("orlando magic",), "us:fl:orlando", "us:fl", "nba"),
    ("Philadelphia 76ers", ("philadelphia 76ers", "76ers", "sixers"), "us:pa:philadelphia", "us:pa", "nba"),
    ("Phoenix Suns", ("phoenix suns",), "us:az:phoenix", "us:az", "nba"),
    ("Portland Trail Blazers", ("portland trail blazers", "trail blazers", "blazers"), "us:or:portland", "us:or", "nba"),
    ("Sacramento Kings", ("sacramento kings",), "us:ca:sacramento", "us:ca", "nba"),
    ("San Antonio Spurs", ("san antonio spurs",), "us:tx:san_antonio", "us:tx", "nba"),
    ("Toronto Raptors", ("toronto raptors", "raptors"), "ca:on:toronto", "ca:on", "nba"),
    ("Utah Jazz", ("utah jazz",), "us:ut:salt_lake_city", "us:ut", "nba"),
    ("Washington Wizards", ("washington wizards",), "us:dc:washington", "us:dc", "nba"),
    # --- MLB (30) ---
    ("Arizona Diamondbacks", ("arizona diamondbacks", "diamondbacks", "d-backs"), "us:az:phoenix", "us:az", "mlb"),
    ("Athletics", ("oakland athletics", "sacramento athletics", "las vegas athletics"), "us:ca:sacramento", "us:ca", "mlb"),
    ("Atlanta Braves", ("atlanta braves", "braves"), "us:ga:atlanta", "us:ga", "mlb"),
    ("Baltimore Orioles", ("baltimore orioles", "orioles"), "us:md:baltimore", "us:md", "mlb"),
    ("Boston Red Sox", ("boston red sox", "red sox"), "us:ma:boston", "us:ma", "mlb"),
    ("Chicago Cubs", ("chicago cubs", "cubs"), "us:il:chicago", "us:il", "mlb"),
    ("Chicago White Sox", ("chicago white sox", "white sox"), "us:il:chicago", "us:il", "mlb"),
    ("Cincinnati Reds", ("cincinnati reds",), "us:oh:cincinnati", "us:oh", "mlb"),
    ("Cleveland Guardians", ("cleveland guardians", "guardians"), "us:oh:cleveland", "us:oh", "mlb"),
    ("Colorado Rockies", ("colorado rockies", "rockies"), "us:co:denver", "us:co", "mlb"),
    ("Detroit Tigers", ("detroit tigers",), "us:mi:detroit", "us:mi", "mlb"),
    ("Houston Astros", ("houston astros", "astros"), "us:tx:houston", "us:tx", "mlb"),
    ("Kansas City Royals", ("kansas city royals",), "us:mo:kansas_city", "us:mo", "mlb"),
    ("Los Angeles Angels", ("los angeles angels", "la angels"), "us:ca:la", "us:ca", "mlb"),
    ("Los Angeles Dodgers", ("los angeles dodgers", "la dodgers", "dodgers"), "us:ca:la", "us:ca", "mlb"),
    ("Miami Marlins", ("miami marlins", "marlins"), "us:fl:miami", "us:fl", "mlb"),
    ("Milwaukee Brewers", ("milwaukee brewers", "brewers"), "us:wi:milwaukee", "us:wi", "mlb"),
    ("Minnesota Twins", ("minnesota twins",), "us:mn:minneapolis", "us:mn", "mlb"),
    ("New York Mets", ("new york mets", "ny mets", "mets"), "us:ny:nyc", "us:ny", "mlb"),
    ("New York Yankees", ("new york yankees", "ny yankees", "yankees"), "us:ny:nyc", "us:ny", "mlb"),
    ("Philadelphia Phillies", ("philadelphia phillies", "phillies"), "us:pa:philadelphia", "us:pa", "mlb"),
    ("Pittsburgh Pirates", ("pittsburgh pirates",), "us:pa:pittsburgh", "us:pa", "mlb"),
    ("San Diego Padres", ("san diego padres", "padres"), "us:ca:san_diego", "us:ca", "mlb"),
    ("San Francisco Giants", ("san francisco giants", "sf giants"), "us:ca:sf", "us:ca", "mlb"),
    ("Seattle Mariners", ("seattle mariners", "mariners"), "us:wa:seattle", "us:wa", "mlb"),
    ("St. Louis Cardinals", ("st. louis cardinals", "st louis cardinals"), "us:mo:st_louis", "us:mo", "mlb"),
    ("Tampa Bay Rays", ("tampa bay rays",), "us:fl:tampa", "us:fl", "mlb"),
    ("Texas Rangers", ("texas rangers",), "us:tx:dallas", "us:tx", "mlb"),
    ("Toronto Blue Jays", ("toronto blue jays", "blue jays"), "ca:on:toronto", "ca:on", "mlb"),
    ("Washington Nationals", ("washington nationals",), "us:dc:washington", "us:dc", "mlb"),
    # --- NHL (32) ---
    ("Anaheim Ducks", ("anaheim ducks",), "us:ca:la", "us:ca", "nhl"),
    ("Boston Bruins", ("boston bruins", "bruins"), "us:ma:boston", "us:ma", "nhl"),
    ("Buffalo Sabres", ("buffalo sabres", "sabres"), "us:ny:buffalo", "us:ny", "nhl"),
    ("Calgary Flames", ("calgary flames",), "ca:ab:calgary", "ca:ab", "nhl"),
    ("Carolina Hurricanes", ("carolina hurricanes",), "us:nc:raleigh", "us:nc", "nhl"),
    ("Chicago Blackhawks", ("chicago blackhawks", "blackhawks"), "us:il:chicago", "us:il", "nhl"),
    ("Colorado Avalanche", ("colorado avalanche",), "us:co:denver", "us:co", "nhl"),
    ("Columbus Blue Jackets", ("columbus blue jackets", "blue jackets"), "us:oh:columbus", "us:oh", "nhl"),
    ("Dallas Stars", ("dallas stars",), "us:tx:dallas", "us:tx", "nhl"),
    ("Detroit Red Wings", ("detroit red wings", "red wings"), "us:mi:detroit", "us:mi", "nhl"),
    ("Edmonton Oilers", ("edmonton oilers", "oilers"), "ca:ab:edmonton", "ca:ab", "nhl"),
    ("Florida Panthers", ("florida panthers",), "us:fl:miami", "us:fl", "nhl"),
    ("Los Angeles Kings", ("los angeles kings", "la kings"), "us:ca:la", "us:ca", "nhl"),
    ("Minnesota Wild", ("minnesota wild",), "us:mn:minneapolis", "us:mn", "nhl"),
    ("Montreal Canadiens", ("montreal canadiens", "canadiens"), "ca:qc:montreal", "ca:qc", "nhl"),
    ("Nashville Predators", ("nashville predators",), "us:tn:nashville", "us:tn", "nhl"),
    ("New Jersey Devils", ("new jersey devils",), "us:nj:newark", "us:nj", "nhl"),
    ("New York Islanders", ("new york islanders", "ny islanders", "islanders"), "us:ny:nyc", "us:ny", "nhl"),
    ("New York Rangers", ("new york rangers", "ny rangers"), "us:ny:nyc", "us:ny", "nhl"),
    ("Ottawa Senators", ("ottawa senators",), "ca:on:ottawa", "ca:on", "nhl"),
    ("Philadelphia Flyers", ("philadelphia flyers", "flyers"), "us:pa:philadelphia", "us:pa", "nhl"),
    ("Pittsburgh Penguins", ("pittsburgh penguins", "penguins"), "us:pa:pittsburgh", "us:pa", "nhl"),
    ("San Jose Sharks", ("san jose sharks",), "us:ca:sf", "us:ca", "nhl"),
    ("Seattle Kraken", ("seattle kraken", "kraken"), "us:wa:seattle", "us:wa", "nhl"),
    ("St. Louis Blues", ("st. louis blues", "st louis blues"), "us:mo:st_louis", "us:mo", "nhl"),
    ("Tampa Bay Lightning", ("tampa bay lightning",), "us:fl:tampa", "us:fl", "nhl"),
    ("Toronto Maple Leafs", ("toronto maple leafs", "maple leafs"), "ca:on:toronto", "ca:on", "nhl"),
    ("Utah Mammoth", ("utah hockey club", "utah mammoth"), "us:ut:salt_lake_city", "us:ut", "nhl"),
    ("Vancouver Canucks", ("vancouver canucks", "canucks"), "ca:bc:vancouver", "ca:bc", "nhl"),
    ("Vegas Golden Knights", ("vegas golden knights", "golden knights"), "us:nv:las_vegas", "us:nv", "nhl"),
    ("Washington Capitals", ("washington capitals",), "us:dc:washington", "us:dc", "nhl"),
    ("Winnipeg Jets", ("winnipeg jets",), "ca:mb:winnipeg", "ca:mb", "nhl"),
]

# Sports-context-only short mascots (prevent matching "heat", "magic", "wild", "jazz", "eagles", etc. blindly)
CONTEXT_ONLY_TEAMS: list[tuple[str, tuple[str, ...], str, str, str]] = [
    ("Philadelphia Eagles", ("eagles",), "us:pa:philadelphia", "us:pa", "nfl"),
    ("Detroit Lions", ("lions",), "us:mi:detroit", "us:mi", "nfl"),
    ("Chicago Bears", ("bears",), "us:il:chicago", "us:il", "nfl"),
    ("Los Angeles Rams", ("rams",), "us:ca:la", "us:ca", "nfl"),
    ("Atlanta Hawks", ("hawks",), "us:ga:atlanta", "us:ga", "nba"),
    ("Milwaukee Bucks", ("bucks",), "us:wi:milwaukee", "us:wi", "nba"),
    ("Miami Heat", ("heat",), "us:fl:miami", "us:fl", "nba"),
    ("Phoenix Suns", ("suns",), "us:az:phoenix", "us:az", "nba"),
    ("Chicago Bulls", ("bulls",), "us:il:chicago", "us:il", "nba"),
    ("Houston Rockets", ("rockets",), "us:tx:houston", "us:tx", "nba"),
    ("Brooklyn Nets", ("nets",), "us:ny:nyc", "us:ny", "nba"),
    ("Orlando Magic", ("magic",), "us:fl:orlando", "us:fl", "nba"),
    ("Utah Jazz", ("jazz",), "us:ut:salt_lake_city", "us:ut", "nba"),
    ("San Antonio Spurs", ("spurs",), "us:tx:san_antonio", "us:tx", "nba"),
    ("Oklahoma City Thunder", ("thunder",), "us:ok:oklahoma_city", "us:ok", "nba"),
    ("New York Giants", ("giants",), "us:ny:nyc", "us:ny", "nfl"),
    ("New York Jets", ("jets",), "us:ny:nyc", "us:ny", "nfl"),
    ("Carolina Panthers", ("panthers",), "us:nc:charlotte", "us:nc", "nfl"),
    ("Minnesota Twins", ("twins",), "us:mn:minneapolis", "us:mn", "mlb"),
    ("Texas Rangers", ("rangers",), "us:tx:dallas", "us:tx", "mlb"),
    ("Kansas City Royals", ("royals",), "us:mo:kansas_city", "us:mo", "mlb"),
    ("Cincinnati Reds", ("reds",), "us:oh:cincinnati", "us:oh", "mlb"),
    ("St. Louis Cardinals", ("cardinals",), "us:mo:st_louis", "us:mo", "mlb"),
    ("Detroit Tigers", ("tigers",), "us:mi:detroit", "us:mi", "mlb"),
    ("Tampa Bay Rays", ("rays",), "us:fl:tampa", "us:fl", "mlb"),
    ("Washington Nationals", ("nationals",), "us:dc:washington", "us:dc", "mlb"),
    ("Sacramento Kings", ("kings",), "us:ca:sacramento", "us:ca", "nba"),
    ("Pittsburgh Pirates", ("pirates",), "us:pa:pittsburgh", "us:pa", "mlb"),
    ("Los Angeles Angels", ("angels",), "us:ca:la", "us:ca", "mlb"),
    ("Dallas Stars", ("stars",), "us:tx:dallas", "us:tx", "nhl"),
    ("Minnesota Wild", ("wild",), "us:mn:minneapolis", "us:mn", "nhl"),
    ("Edmonton Oilers", ("oilers",), "ca:ab:edmonton", "ca:ab", "nhl"),
    ("Anaheim Ducks", ("ducks",), "us:ca:la", "us:ca", "nhl"),
    ("San Jose Sharks", ("sharks",), "us:ca:sf", "us:ca", "nhl"),
    ("New Jersey Devils", ("devils",), "us:nj:newark", "us:nj", "nhl"),
    ("Washington Capitals", ("capitals", "caps"), "us:dc:washington", "us:dc", "nhl"),
    ("Colorado Avalanche", ("avalanche",), "us:co:denver", "us:co", "nhl"),
]

# ---------------------------------------------------------------------------
# Household Entity Catalog (canonical, aliases, entity_type, familiarity, macro_hint)
# ---------------------------------------------------------------------------

NAMED_ENTITIES: list[tuple[str, tuple[str, ...], str, float, str]] = [
    # Entertainers / Pop Culture
    ("Taylor Swift", ("taylor swift",), "person_entertainer", 3.9, "entertainment_celebrity"),
    ("Travis Kelce", ("travis kelce",), "person_athlete", 3.6, "sports"),
    ("Beyoncé", ("beyoncé", "beyonce"), "person_entertainer", 3.8, "entertainment_celebrity"),
    ("Drake", ("drake",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Kendrick Lamar", ("kendrick lamar",), "person_entertainer", 3.7, "entertainment_celebrity"),
    ("Kanye West", ("kanye west", "kanye", "ye west"), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Rihanna", ("rihanna",), "person_entertainer", 3.7, "entertainment_celebrity"),
    ("Lady Gaga", ("lady gaga",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Adele", ("adele",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Bad Bunny", ("bad bunny",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Sabrina Carpenter", ("sabrina carpenter",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Billie Eilish", ("billie eilish",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Olivia Rodrigo", ("olivia rodrigo",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Ariana Grande", ("ariana grande",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Dua Lipa", ("dua lipa",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("The Weeknd", ("the weeknd",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Bruno Mars", ("bruno mars",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Justin Bieber", ("justin bieber",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("SZA", ("sza",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Chappell Roan", ("chappell roan",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Charli XCX", ("charli xcx",), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("Morgan Wallen", ("morgan wallen",), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("Frank Ocean", ("frank ocean",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Eminem", ("eminem",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Jay-Z", ("jay-z", "jay z"), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Snoop Dogg", ("snoop dogg",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Katy Perry", ("katy perry",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Doja Cat", ("doja cat",), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("Cardi B", ("cardi b",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Nicki Minaj", ("nicki minaj",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Shakira", ("shakira",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Coldplay", ("coldplay",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Oasis", ("oasis",), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("BTS", ("bts",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Miley Cyrus", ("miley cyrus",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Selena Gomez", ("selena gomez",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Ed Sheeran", ("ed sheeran",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Harry Styles", ("harry styles",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Post Malone", ("post malone",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Lana Del Rey", ("lana del rey",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Playboi Carti", ("playboi carti",), "person_entertainer", 2.9, "entertainment_celebrity"),
    ("Travis Scott", ("travis scott",), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("J. Cole", ("j. cole", "j cole"), "person_entertainer", 3.1, "entertainment_celebrity"),
    ("Sean Combs", ("sean combs", "diddy", "p. diddy"), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Leonardo DiCaprio", ("leonardo dicaprio", "dicaprio"), "person_entertainer", 3.7, "entertainment_celebrity"),
    ("Timothée Chalamet", ("timothée chalamet", "timothee chalamet", "chalamet"), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Zendaya", ("zendaya",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Tom Holland", ("tom holland",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Margot Robbie", ("margot robbie",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Ryan Gosling", ("ryan gosling",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Brad Pitt", ("brad pitt",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("George Clooney", ("george clooney",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Tom Cruise", ("tom cruise",), "person_entertainer", 3.7, "entertainment_celebrity"),
    ("Dwayne Johnson", ("dwayne johnson", "the rock"), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Emma Stone", ("emma stone",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Scarlett Johansson", ("scarlett johansson",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Robert Downey Jr.", ("robert downey jr.", "robert downey jr", "rdj"), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Cillian Murphy", ("cillian murphy",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Christopher Nolan", ("christopher nolan",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Greta Gerwig", ("greta gerwig",), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("Quentin Tarantino", ("quentin tarantino",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Martin Scorsese", ("martin scorsese",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Steven Spielberg", ("steven spielberg",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Sydney Sweeney", ("sydney sweeney",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Florence Pugh", ("florence pugh",), "person_entertainer", 3.1, "entertainment_celebrity"),
    ("Pedro Pascal", ("pedro pascal",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Paul Mescal", ("paul mescal",), "person_entertainer", 2.9, "entertainment_celebrity"),
    ("Austin Butler", ("austin butler",), "person_entertainer", 3.0, "entertainment_celebrity"),
    ("Jennifer Lawrence", ("jennifer lawrence",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Meryl Streep", ("meryl streep",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Anne Hathaway", ("anne hathaway",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Nicole Kidman", ("nicole kidman",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Adam Sandler", ("adam sandler",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Ryan Reynolds", ("ryan reynolds",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Blake Lively", ("blake lively",), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("Kim Kardashian", ("kim kardashian",), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Kylie Jenner", ("kylie jenner",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Kendall Jenner", ("kendall jenner",), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("Joe Rogan", ("joe rogan",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("MrBeast", ("mrbeast", "mr beast", "jimmy donaldson"), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Oprah Winfrey", ("oprah winfrey", "oprah"), "person_entertainer", 3.6, "entertainment_celebrity"),
    ("Ben Affleck", ("ben affleck",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Jennifer Lopez", ("jennifer lopez", "j-lo", "jlo"), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Matt Damon", ("matt damon",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Keanu Reeves", ("keanu reeves",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Michael B. Jordan", ("michael b. jordan", "michael b jordan"), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Glen Powell", ("glen powell",), "person_entertainer", 3.0, "entertainment_celebrity"),
    ("Jessie Buckley", ("jessie buckley",), "person_entertainer", 2.5, "entertainment_celebrity"),
    ("Robert Pattinson", ("robert pattinson",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Aaron Taylor-Johnson", ("aaron taylor-johnson",), "person_entertainer", 2.9, "entertainment_celebrity"),
    ("Henry Cavill", ("henry cavill",), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("Theo James", ("theo james",), "person_entertainer", 2.7, "entertainment_celebrity"),
    ("Pope Leo XIV", ("pope leo xiv", "pope leo"), "person_politician", 3.3, "science_weird_religion"),
    ("Pope Francis", ("pope francis",), "person_politician", 3.5, "science_weird_religion"),
    ("King Charles", ("king charles",), "person_politician", 3.4, "politics_law"),
    ("Prince William", ("prince william",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Prince Harry", ("prince harry",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Meghan Markle", ("meghan markle",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Banksy", ("banksy",), "person_entertainer", 3.1, "entertainment_celebrity"),
    ("Jean-Michel Basquiat", ("basquiat",), "person_entertainer", 2.9, "entertainment_celebrity"),
    ("Andy Warhol", ("andy warhol", "warhol"), "person_entertainer", 3.1, "entertainment_celebrity"),
    ("Pablo Picasso", ("picasso",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Damien Hirst", ("damien hirst",), "person_entertainer", 2.4, "entertainment_celebrity"),
    ("Jeff Koons", ("jeff koons",), "person_entertainer", 2.4, "entertainment_celebrity"),
    ("Yayoi Kusama", ("yayoi kusama", "kusama"), "person_entertainer", 2.6, "entertainment_celebrity"),
    ("Stephen A. Smith", ("stephen a. smith", "stephen a smith"), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("Jimmy Kimmel", ("jimmy kimmel",), "person_entertainer", 3.1, "entertainment_celebrity"),
    ("Conan O'Brien", ("conan o'brien", "conan obrien"), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("George R.R. Martin", ("george r.r. martin", "george rr martin"), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("Kylie Kelce", ("kylie kelce",), "person_entertainer", 2.7, "entertainment_celebrity"),
    ("Jason Kelce", ("jason kelce",), "person_athlete", 3.1, "sports"),
    ("Josh Allen", ("josh allen",), "person_athlete", 3.4, "sports"),
    ("Hailee Steinfeld", ("hailee steinfeld",), "person_entertainer", 3.0, "entertainment_celebrity"),
    ("Dakota Johnson", ("dakota johnson",), "person_entertainer", 3.0, "entertainment_celebrity"),
    ("Charlize Theron", ("charlize theron",), "person_entertainer", 3.2, "entertainment_celebrity"),
    ("Hugh Jackman", ("hugh jackman",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Daniel Craig", ("daniel craig",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Celine Dion", ("celine dion",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Dolly Parton", ("dolly parton",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Bruce Springsteen", ("bruce springsteen",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Paul McCartney", ("paul mccartney",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Madonna", ("madonna",), "person_entertainer", 3.5, "entertainment_celebrity"),
    ("Elton John", ("elton john",), "person_entertainer", 3.5, "entertainment_celebrity"),
    # Athletes
    ("LeBron James", ("lebron james", "lebron"), "person_athlete", 3.8, "sports"),
    ("Stephen Curry", ("stephen curry", "steph curry"), "person_athlete", 3.7, "sports"),
    ("Kevin Durant", ("kevin durant",), "person_athlete", 3.5, "sports"),
    ("Nikola Jokic", ("nikola jokic", "nikola jokić", "jokic"), "person_athlete", 3.4, "sports"),
    ("Luka Doncic", ("luka doncic", "luka dončić"), "person_athlete", 3.4, "sports"),
    ("Giannis Antetokounmpo", ("giannis antetokounmpo", "giannis"), "person_athlete", 3.4, "sports"),
    ("Joel Embiid", ("joel embiid",), "person_athlete", 3.2, "sports"),
    ("Jayson Tatum", ("jayson tatum",), "person_athlete", 3.3, "sports"),
    ("Shai Gilgeous-Alexander", ("shai gilgeous-alexander",), "person_athlete", 3.1, "sports"),
    ("Victor Wembanyama", ("victor wembanyama", "wembanyama", "wemby"), "person_athlete", 3.3, "sports"),
    ("Anthony Edwards", ("anthony edwards",), "person_athlete", 3.2, "sports"),
    ("Cooper Flagg", ("cooper flagg",), "person_athlete", 2.9, "sports"),
    ("Bronny James", ("bronny james",), "person_athlete", 3.1, "sports"),
    ("Michael Jordan", ("michael jordan",), "person_athlete", 3.8, "sports"),
    ("Patrick Mahomes", ("patrick mahomes", "mahomes"), "person_athlete", 3.7, "sports"),
    ("Lamar Jackson", ("lamar jackson",), "person_athlete", 3.4, "sports"),
    ("Joe Burrow", ("joe burrow",), "person_athlete", 3.4, "sports"),
    ("Jalen Hurts", ("jalen hurts",), "person_athlete", 3.3, "sports"),
    ("Dak Prescott", ("dak prescott",), "person_athlete", 3.2, "sports"),
    ("Aaron Rodgers", ("aaron rodgers",), "person_athlete", 3.5, "sports"),
    ("Tom Brady", ("tom brady",), "person_athlete", 3.8, "sports"),
    ("Brock Purdy", ("brock purdy",), "person_athlete", 3.1, "sports"),
    ("C.J. Stroud", ("c.j. stroud", "cj stroud"), "person_athlete", 3.0, "sports"),
    ("Caleb Williams", ("caleb williams",), "person_athlete", 3.1, "sports"),
    ("Jayden Daniels", ("jayden daniels",), "person_athlete", 3.0, "sports"),
    ("Jordan Love", ("jordan love",), "person_athlete", 3.0, "sports"),
    ("Justin Jefferson", ("justin jefferson",), "person_athlete", 3.2, "sports"),
    ("Tyreek Hill", ("tyreek hill",), "person_athlete", 3.2, "sports"),
    ("Saquon Barkley", ("saquon barkley",), "person_athlete", 3.3, "sports"),
    ("Christian McCaffrey", ("christian mccaffrey",), "person_athlete", 3.2, "sports"),
    ("Derrick Henry", ("derrick henry",), "person_athlete", 3.1, "sports"),
    ("Bill Belichick", ("bill belichick", "belichick"), "person_athlete", 3.5, "sports"),
    ("Andy Reid", ("andy reid",), "person_athlete", 3.3, "sports"),
    ("Shohei Ohtani", ("shohei ohtani", "ohtani"), "person_athlete", 3.7, "sports"),
    ("Aaron Judge", ("aaron judge",), "person_athlete", 3.4, "sports"),
    ("Juan Soto", ("juan soto",), "person_athlete", 3.2, "sports"),
    ("Mookie Betts", ("mookie betts",), "person_athlete", 3.2, "sports"),
    ("Freddie Freeman", ("freddie freeman",), "person_athlete", 3.1, "sports"),
    ("Bryce Harper", ("bryce harper",), "person_athlete", 3.2, "sports"),
    ("Paul Skenes", ("paul skenes",), "person_athlete", 2.9, "sports"),
    ("Mike Trout", ("mike trout",), "person_athlete", 3.3, "sports"),
    ("Connor McDavid", ("connor mcdavid", "mcdavid"), "person_athlete", 3.4, "sports"),
    ("Alex Ovechkin", ("alex ovechkin", "ovechkin"), "person_athlete", 3.4, "sports"),
    ("Sidney Crosby", ("sidney crosby",), "person_athlete", 3.3, "sports"),
    ("Lionel Messi", ("lionel messi", "messi"), "person_athlete", 3.9, "sports"),
    ("Cristiano Ronaldo", ("cristiano ronaldo", "ronaldo"), "person_athlete", 3.9, "sports"),
    ("Kylian Mbappé", ("kylian mbappé", "kylian mbappe", "mbappe"), "person_athlete", 3.5, "sports"),
    ("Erling Haaland", ("erling haaland", "haaland"), "person_athlete", 3.3, "sports"),
    ("Lamine Yamal", ("lamine yamal",), "person_athlete", 3.1, "sports"),
    ("Jude Bellingham", ("jude bellingham",), "person_athlete", 3.1, "sports"),
    ("Novak Djokovic", ("novak djokovic", "djokovic"), "person_athlete", 3.5, "sports"),
    ("Carlos Alcaraz", ("carlos alcaraz", "alcaraz"), "person_athlete", 3.3, "sports"),
    ("Jannik Sinner", ("jannik sinner", "sinner"), "person_athlete", 3.1, "sports"),
    ("Coco Gauff", ("coco gauff",), "person_athlete", 3.2, "sports"),
    ("Serena Williams", ("serena williams",), "person_athlete", 3.6, "sports"),
    ("Tiger Woods", ("tiger woods",), "person_athlete", 3.7, "sports"),
    ("Rory McIlroy", ("rory mcilroy",), "person_athlete", 3.3, "sports"),
    ("Scottie Scheffler", ("scottie scheffler",), "person_athlete", 3.2, "sports"),
    ("Bryson DeChambeau", ("bryson dechambeau",), "person_athlete", 3.1, "sports"),
    ("Max Verstappen", ("max verstappen", "verstappen"), "person_athlete", 3.4, "sports"),
    ("Lewis Hamilton", ("lewis hamilton",), "person_athlete", 3.5, "sports"),
    ("Lando Norris", ("lando norris",), "person_athlete", 3.1, "sports"),
    ("Caitlin Clark", ("caitlin clark",), "person_athlete", 3.5, "sports"),
    ("Angel Reese", ("angel reese",), "person_athlete", 3.1, "sports"),
    ("Simone Biles", ("simone biles",), "person_athlete", 3.6, "sports"),
    ("Jon Jones", ("jon jones",), "person_athlete", 3.2, "sports"),
    ("Conor McGregor", ("conor mcgregor", "mcgregor"), "person_athlete", 3.5, "sports"),
    ("Jake Paul", ("jake paul",), "person_athlete", 3.3, "sports"),
    ("Mike Tyson", ("mike tyson",), "person_athlete", 3.6, "sports"),
    ("Canelo Alvarez", ("canelo alvarez", "canelo"), "person_athlete", 3.2, "sports"),
    ("Arch Manning", ("arch manning",), "person_athlete", 2.9, "sports"),
    # Politicians & Public Figures (note homonym guards: Nate Silver, Bill Gates, George Washington)
    ("Donald Trump", ("donald trump", "trump"), "person_politician", 3.9, "politics_law"),
    ("Kamala Harris", ("kamala harris", "kamala"), "person_politician", 3.7, "politics_law"),
    ("Joe Biden", ("joe biden", "biden"), "person_politician", 3.8, "politics_law"),
    ("JD Vance", ("jd vance", "j.d. vance"), "person_politician", 3.6, "politics_law"),
    ("Gavin Newsom", ("gavin newsom", "newsom"), "person_politician", 3.4, "politics_law"),
    ("Ron DeSantis", ("ron desantis", "desantis"), "person_politician", 3.4, "politics_law"),
    ("Nikki Haley", ("nikki haley",), "person_politician", 3.2, "politics_law"),
    ("Pete Buttigieg", ("pete buttigieg", "buttigieg"), "person_politician", 3.2, "politics_law"),
    ("Alexandria Ocasio-Cortez", ("alexandria ocasio-cortez", "ocasio-cortez", "aoc"), "person_politician", 3.4, "politics_law"),
    ("Bernie Sanders", ("bernie sanders",), "person_politician", 3.5, "politics_law"),
    ("Elizabeth Warren", ("elizabeth warren",), "person_politician", 3.2, "politics_law"),
    ("Josh Shapiro", ("josh shapiro",), "person_politician", 3.0, "politics_law"),
    ("Gretchen Whitmer", ("gretchen whitmer",), "person_politician", 3.0, "politics_law"),
    ("JB Pritzker", ("jb pritzker", "j.b. pritzker", "pritzker"), "person_politician", 2.9, "politics_law"),
    ("Tim Walz", ("tim walz",), "person_politician", 3.2, "politics_law"),
    ("Marco Rubio", ("marco rubio",), "person_politician", 3.3, "politics_law"),
    ("Ted Cruz", ("ted cruz",), "person_politician", 3.3, "politics_law"),
    ("Mike Johnson", ("mike johnson",), "person_politician", 3.1, "politics_law"),
    ("Chuck Schumer", ("chuck schumer",), "person_politician", 3.1, "politics_law"),
    ("Nancy Pelosi", ("nancy pelosi",), "person_politician", 3.4, "politics_law"),
    ("RFK Jr.", ("rfk jr.", "rfk jr", "robert f. kennedy jr."), "person_politician", 3.5, "politics_law"),
    ("Vivek Ramaswamy", ("vivek ramaswamy",), "person_politician", 3.1, "politics_law"),
    ("Tucker Carlson", ("tucker carlson",), "person_politician", 3.3, "politics_law"),
    ("Mark Cuban", ("mark cuban",), "person_politician", 3.4, "politics_law"),
    ("Jerome Powell", ("jerome powell", "powell"), "person_politician", 3.5, "economy_weather"),
    ("Scott Bessent", ("scott bessent",), "person_politician", 2.7, "economy_weather"),
    ("Kevin Warsh", ("kevin warsh",), "person_politician", 2.5, "economy_weather"),
    ("Vladimir Putin", ("vladimir putin", "putin"), "person_politician", 3.8, "politics_law"),
    ("Volodymyr Zelenskyy", ("volodymyr zelenskyy", "zelenskyy", "zelensky"), "person_politician", 3.6, "politics_law"),
    ("Xi Jinping", ("xi jinping",), "person_politician", 3.6, "politics_law"),
    ("Benjamin Netanyahu", ("benjamin netanyahu", "netanyahu"), "person_politician", 3.4, "politics_law"),
    ("Keir Starmer", ("keir starmer",), "person_politician", 3.1, "politics_law"),
    ("Emmanuel Macron", ("emmanuel macron", "macron"), "person_politician", 3.3, "politics_law"),
    ("Javier Milei", ("javier milei", "milei"), "person_politician", 3.1, "politics_law"),
    ("Claudia Sheinbaum", ("claudia sheinbaum",), "person_politician", 2.9, "politics_law"),
    ("Justin Trudeau", ("justin trudeau", "trudeau"), "person_politician", 3.3, "politics_law"),
    ("Mark Carney", ("mark carney",), "person_politician", 2.9, "politics_law"),
    ("Narendra Modi", ("narendra modi", "modi"), "person_politician", 3.3, "politics_law"),
    ("Kim Jong Un", ("kim jong un", "kim jong-un"), "person_politician", 3.4, "politics_law"),
    ("Zohran Mamdani", ("zohran mamdani", "mamdani"), "person_politician", 2.9, "politics_law"),
    ("Eric Adams", ("eric adams",), "person_politician", 3.0, "politics_law"),
    ("Andrew Cuomo", ("andrew cuomo", "cuomo"), "person_politician", 3.1, "politics_law"),
    ("Barack Obama", ("barack obama", "obama"), "person_politician", 3.8, "politics_law"),
    ("Michelle Obama", ("michelle obama",), "person_politician", 3.6, "politics_law"),
    ("Hillary Clinton", ("hillary clinton",), "person_politician", 3.5, "politics_law"),
    ("George Washington", ("george washington",), "person_politician", 3.5, "politics_law"),
    ("Nate Silver", ("nate silver",), "person_politician", 3.0, "politics_law"),
    ("Bill Gates", ("bill gates",), "person_politician", 3.7, "tech_ai"),
    ("Elon Musk", ("elon musk", "musk"), "person_politician", 3.9, "tech_ai"),
    ("Sam Altman", ("sam altman",), "person_politician", 3.5, "tech_ai"),
    ("Dario Amodei", ("dario amodei",), "person_politician", 2.8, "tech_ai"),
    ("Sundar Pichai", ("sundar pichai",), "person_politician", 3.0, "tech_ai"),
    ("Satya Nadella", ("satya nadella",), "person_politician", 3.0, "tech_ai"),
    ("Tim Cook", ("tim cook",), "person_politician", 3.3, "tech_ai"),
    ("Mark Zuckerberg", ("mark zuckerberg", "zuckerberg"), "person_politician", 3.7, "tech_ai"),
    ("Jensen Huang", ("jensen huang",), "person_politician", 3.2, "tech_ai"),
    ("Jeff Bezos", ("jeff bezos", "bezos"), "person_politician", 3.7, "tech_ai"),
    ("Warren Buffett", ("warren buffett", "buffett"), "person_politician", 3.6, "economy_weather"),
    ("Jamie Dimon", ("jamie dimon",), "person_politician", 3.1, "economy_weather"),
    ("Peter Thiel", ("peter thiel",), "person_politician", 3.0, "tech_ai"),
    ("Tulsi Gabbard", ("tulsi gabbard",), "person_politician", 3.1, "politics_law"),
    ("Pete Hegseth", ("pete hegseth",), "person_politician", 3.0, "politics_law"),
    ("Kash Patel", ("kash patel",), "person_politician", 2.9, "politics_law"),
    ("Pam Bondi", ("pam bondi",), "person_politician", 2.9, "politics_law"),
    ("Luigi Mangione", ("luigi mangione",), "person_politician", 3.1, "politics_law"),
    ("Satoshi Nakamoto", ("satoshi nakamoto", "satoshi"), "concept", 3.0, "tech_ai"),
    # Religious / Existential / Cosmic Figures
    ("Jesus Christ", ("jesus christ", "jesus"), "concept", 3.9, "science_weird_religion"),
    ("Aliens / UFOs", ("aliens exist", "ufo", "uap", "extraterrestrial"), "concept", 3.7, "science_weird_religion"),
    # Tech & Companies
    ("OpenAI", ("openai", "open ai", "chatgpt"), "company", 3.7, "tech_ai"),
    ("Anthropic", ("anthropic", "claude"), "company", 3.4, "tech_ai"),
    ("Google", ("google", "alphabet", "gemini"), "company", 3.8, "tech_ai"),
    ("Apple", ("apple inc", "apple", "iphone"), "company", 3.8, "tech_ai"),
    ("Meta", ("meta platforms", "meta", "facebook", "instagram", "threads"), "company", 3.7, "tech_ai"),
    ("Microsoft", ("microsoft",), "company", 3.7, "tech_ai"),
    ("Tesla", ("tesla", "cybertruck"), "company", 3.8, "tech_ai"),
    ("SpaceX", ("spacex", "starship"), "company", 3.7, "tech_ai"),
    ("xAI", ("xai", "grok"), "company", 3.2, "tech_ai"),
    ("Nvidia", ("nvidia",), "company", 3.7, "tech_ai"),
    ("Amazon", ("amazon",), "company", 3.8, "tech_ai"),
    ("Netflix", ("netflix",), "company", 3.7, "entertainment_celebrity"),
    ("Disney", ("disney",), "company", 3.7, "entertainment_celebrity"),
    ("Warner Bros", ("warner bros", "warner brothers", "wbd"), "company", 3.3, "entertainment_celebrity"),
    ("Paramount", ("paramount",), "company", 3.1, "entertainment_celebrity"),
    ("Spotify", ("spotify",), "company", 3.4, "entertainment_celebrity"),
    ("TikTok", ("tiktok", "tik tok", "bytedance"), "company", 3.7, "tech_ai"),
    ("Boeing", ("boeing",), "company", 3.5, "economy_weather"),
    ("Spirit Airlines", ("spirit airlines",), "company", 3.2, "economy_weather"),
    ("JetBlue", ("jetblue",), "company", 3.0, "economy_weather"),
    ("Southwest Airlines", ("southwest airlines",), "company", 3.2, "economy_weather"),
    ("Delta Air Lines", ("delta air lines", "delta airlines"), "company", 3.2, "economy_weather"),
    ("United Airlines", ("united airlines",), "company", 3.2, "economy_weather"),
    ("American Airlines", ("american airlines",), "company", 3.2, "economy_weather"),
    ("Uber", ("uber",), "company", 3.5, "tech_ai"),
    ("Airbnb", ("airbnb",), "company", 3.4, "tech_ai"),
    ("DoorDash", ("doordash",), "company", 3.2, "economy_weather"),
    ("DeepSeek", ("deepseek",), "company", 3.2, "tech_ai"),
    ("Perplexity", ("perplexity ai", "perplexity"), "company", 2.9, "tech_ai"),
    ("Stripe", ("stripe",), "company", 3.2, "tech_ai"),
    ("Databricks", ("databricks",), "company", 2.9, "tech_ai"),
    ("Palantir", ("palantir",), "company", 3.1, "tech_ai"),
    ("Intel", ("intel",), "company", 3.4, "tech_ai"),
    ("AMD", ("amd",), "company", 3.2, "tech_ai"),
    ("Sony", ("sony",), "company", 3.4, "tech_ai"),
    ("Nintendo", ("nintendo",), "company", 3.6, "entertainment_celebrity"),
    ("Rockstar Games", ("rockstar games", "take-two"), "company", 3.2, "entertainment_celebrity"),
    ("Reddit", ("reddit",), "company", 3.3, "tech_ai"),
    ("Roblox", ("roblox",), "company", 3.2, "entertainment_celebrity"),
    ("Coinbase", ("coinbase",), "company", 3.2, "tech_ai"),
    ("Robinhood", ("robinhood",), "company", 3.2, "economy_weather"),
    ("Starbucks", ("starbucks",), "company", 3.5, "economy_weather"),
    ("McDonald's", ("mcdonald's", "mcdonalds"), "company", 3.6, "economy_weather"),
    ("Costco", ("costco",), "company", 3.5, "economy_weather"),
    ("Walmart", ("walmart",), "company", 3.5, "economy_weather"),
    ("Nike", ("nike",), "company", 3.5, "economy_weather"),
    ("Ford", ("ford motor", "ford"), "company", 3.3, "economy_weather"),
    ("General Motors", ("general motors",), "company", 3.2, "economy_weather"),
    ("Rivian", ("rivian",), "company", 2.9, "tech_ai"),
    ("Waymo", ("waymo",), "company", 3.2, "tech_ai"),
    ("Blue Origin", ("blue origin",), "company", 3.0, "tech_ai"),
    ("Neuralink", ("neuralink",), "company", 3.2, "tech_ai"),
    ("Pfizer", ("pfizer",), "company", 3.3, "economy_weather"),
    ("Eli Lilly", ("eli lilly",), "company", 3.1, "economy_weather"),
    ("Novo Nordisk", ("novo nordisk", "ozempic"), "company", 3.2, "economy_weather"),
    ("GameStop", ("gamestop",), "company", 3.3, "economy_weather"),
    ("AMC", ("amc entertainment", "amc theatres", "amc theaters"), "company", 3.1, "entertainment_celebrity"),
    ("WeWork", ("wework",), "company", 3.0, "economy_weather"),
    ("Red Lobster", ("red lobster",), "company", 3.2, "economy_weather"),
    ("Big Lots", ("big lots",), "company", 2.9, "economy_weather"),
    ("Party City", ("party city",), "company", 3.0, "economy_weather"),
    ("Joann", ("joann fabrics", "joann"), "company", 2.8, "economy_weather"),
    ("Rite Aid", ("rite aid",), "company", 2.9, "economy_weather"),
    ("Sears", ("sears",), "company", 3.0, "economy_weather"),
    ("Hooters", ("hooters",), "company", 3.0, "economy_weather"),
    ("Peloton", ("peloton",), "company", 3.1, "economy_weather"),
    ("Carvana", ("carvana",), "company", 2.9, "economy_weather"),
    ("Goldman Sachs", ("goldman sachs",), "company", 3.3, "economy_weather"),
    ("JPMorgan", ("jpmorgan", "jp morgan", "chase bank"), "company", 3.3, "economy_weather"),
    ("BlackRock", ("blackrock",), "company", 3.1, "economy_weather"),
    ("Berkshire Hathaway", ("berkshire hathaway",), "company", 3.3, "economy_weather"),
    ("Twitter / X", ("x corp", "twitter"), "company", 3.5, "tech_ai"),
    ("Telegram", ("telegram",), "company", 3.0, "tech_ai"),
    ("Discord", ("discord",), "company", 3.0, "tech_ai"),
    ("Anduril", ("anduril",), "company", 2.8, "tech_ai"),
    ("CoreWeave", ("coreweave",), "company", 2.4, "tech_ai"),
    ("Klarna", ("klarna",), "company", 2.8, "tech_ai"),
    ("Shein", ("shein",), "company", 3.0, "economy_weather"),
    ("FanDuel", ("fanduel",), "company", 3.0, "economy_weather"),
    ("DraftKings", ("draftkings",), "company", 3.0, "economy_weather"),
    ("A24", ("a24",), "company", 3.0, "entertainment_celebrity"),
    ("HBO", ("hbo",), "company", 3.4, "entertainment_celebrity"),
    ("CNN", ("cnn",), "company", 3.2, "politics_law"),
    ("Fox News", ("fox news",), "company", 3.2, "politics_law"),
    ("MSNBC", ("msnbc",), "company", 3.0, "politics_law"),
    ("Federal Reserve", ("federal reserve", "the fed", "fomc"), "company", 3.5, "economy_weather"),
    ("Supreme Court", ("supreme court", "scotus"), "company", 3.6, "politics_law"),
    ("NASA", ("nasa",), "company", 3.5, "science_weird_religion"),
    ("U.S. Congress", ("congress", "u.s. senate", "u.s. house"), "company", 3.4, "politics_law"),
    ("NATO", ("nato",), "company", 3.4, "politics_law"),
    # Movies / Shows / Games / Works
    ("GTA VI", ("grand theft auto vi", "grand theft auto 6", "gta vi", "gta 6"), "movie_show_game", 3.8, "entertainment_celebrity"),
    ("Avengers: Doomsday", ("avengers: doomsday", "avengers doomsday"), "movie_show_game", 3.4, "entertainment_celebrity"),
    ("Avengers: Secret Wars", ("avengers: secret wars", "avengers secret wars"), "movie_show_game", 3.2, "entertainment_celebrity"),
    ("Avengers", ("avengers",), "movie_show_game", 3.5, "entertainment_celebrity"),
    ("Dune", ("dune: part three", "dune 3", "dune messiah", "dune"), "movie_show_game", 3.4, "entertainment_celebrity"),
    ("Avatar", ("avatar: fire and ash", "avatar 3", "avatar"), "movie_show_game", 3.4, "entertainment_celebrity"),
    ("Spider-Man", ("spider-man", "spiderman"), "movie_show_game", 3.5, "entertainment_celebrity"),
    ("The Batman", ("the batman", "batman"), "movie_show_game", 3.4, "entertainment_celebrity"),
    ("Superman", ("superman",), "movie_show_game", 3.4, "entertainment_celebrity"),
    ("James Bond", ("james bond", "007"), "movie_show_game", 3.6, "entertainment_celebrity"),
    ("Star Wars", ("star wars",), "movie_show_game", 3.6, "entertainment_celebrity"),
    ("Shrek 5", ("shrek 5",), "movie_show_game", 3.3, "entertainment_celebrity"),
    ("Toy Story 5", ("toy story 5",), "movie_show_game", 3.3, "entertainment_celebrity"),
    ("Frozen 3", ("frozen 3",), "movie_show_game", 3.2, "entertainment_celebrity"),
    ("Zootopia 2", ("zootopia 2",), "movie_show_game", 3.1, "entertainment_celebrity"),
    ("Wicked", ("wicked: for good", "wicked"), "movie_show_game", 3.3, "entertainment_celebrity"),
    ("The Odyssey", ("the odyssey",), "movie_show_game", 3.0, "entertainment_celebrity"),
    ("Switch 2", ("nintendo switch 2", "switch 2"), "movie_show_game", 3.5, "tech_ai"),
    ("PlayStation 6", ("playstation 6", "ps6"), "movie_show_game", 3.2, "tech_ai"),
    ("Half-Life 3", ("half-life 3", "half life 3"), "movie_show_game", 3.1, "entertainment_celebrity"),
    ("Elder Scrolls VI", ("elder scrolls vi", "elder scrolls 6"), "movie_show_game", 3.1, "entertainment_celebrity"),
    ("Silksong", ("hollow knight: silksong", "silksong"), "movie_show_game", 2.9, "entertainment_celebrity"),
    ("The Winds of Winter", ("winds of winter",), "movie_show_game", 3.2, "entertainment_celebrity"),
    ("Stranger Things", ("stranger things",), "movie_show_game", 3.5, "entertainment_celebrity"),
    ("Severance", ("severance",), "movie_show_game", 3.1, "entertainment_celebrity"),
    ("The Last of Us", ("the last of us",), "movie_show_game", 3.3, "entertainment_celebrity"),
    ("White Lotus", ("the white lotus", "white lotus"), "movie_show_game", 3.2, "entertainment_celebrity"),
    ("Squid Game", ("squid game",), "movie_show_game", 3.4, "entertainment_celebrity"),
    ("The Bear", ("the bear",), "movie_show_game", 3.1, "entertainment_celebrity"),
    ("Sinners", ("sinners",), "movie_show_game", 2.9, "entertainment_celebrity"),
    ("One Battle After Another", ("one battle after another",), "movie_show_game", 2.8, "entertainment_celebrity"),
    ("Marty Supreme", ("marty supreme",), "movie_show_game", 2.7, "entertainment_celebrity"),
    ("Hamnet", ("hamnet",), "movie_show_game", 2.5, "entertainment_celebrity"),
    ("Jurassic World", ("jurassic world",), "movie_show_game", 3.1, "entertainment_celebrity"),
    ("Fantastic Four", ("fantastic four",), "movie_show_game", 3.1, "entertainment_celebrity"),
    ("Mission: Impossible", ("mission: impossible", "mission impossible"), "movie_show_game", 3.3, "entertainment_celebrity"),
    ("28 Years Later", ("28 years later",), "movie_show_game", 2.8, "entertainment_celebrity"),
    ("Project Hail Mary", ("project hail mary",), "movie_show_game", 2.8, "entertainment_celebrity"),
    ("Artemis", ("artemis ii", "artemis iii", "artemis"), "concept", 3.1, "science_weird_religion"),
    # Commodities / Everyday Consumer Staples / Macro Benchmarks
    ("Ground Beef", ("ground beef",), "commodity", 3.3, "economy_weather"),
    ("Gasoline", ("gasoline", "gas prices", "price of gas", "gallon of gas", "avg gas", "average gas", "regular gas"), "commodity", 3.5, "economy_weather"),
    ("Eggs", ("dozen eggs", "price of eggs", "egg prices", "eggs"), "commodity", 3.5, "economy_weather"),
    ("Coffee", ("coffee prices", "price of coffee", "cup of coffee", "coffee"), "commodity", 3.1, "economy_weather"),
    ("Milk", ("gallon of milk", "milk prices", "price of milk", "milk"), "commodity", 3.1, "economy_weather"),
    ("Butter", ("butter prices", "price of butter", "butter"), "commodity", 2.9, "economy_weather"),
    ("Beef", ("beef prices", "price of beef", "beef", "steak"), "commodity", 3.1, "economy_weather"),
    ("Bread", ("loaf of bread", "bread prices", "price of bread"), "commodity", 2.9, "economy_weather"),
    ("Gold", ("gold price", "price of gold", "gold"), "commodity", 3.2, "economy_weather"),
    ("Crude Oil", ("crude oil", "wti oil", "brent crude", "oil price", "price of oil"), "commodity", 3.2, "economy_weather"),
    ("Mortgage Rates", ("mortgage rate", "mortgage rates", "30-year mortgage"), "commodity", 3.3, "economy_weather"),
    ("Home Prices", ("median home price", "home prices", "housing prices", "housing market"), "commodity", 3.2, "economy_weather"),
    ("Rent", ("median rent", "rent prices", "average rent"), "commodity", 3.1, "economy_weather"),
    ("U.S. Inflation (CPI)", ("inflation", "cpi"), "concept", 3.3, "economy_weather"),
    ("U.S. Recession", ("recession",), "concept", 3.5, "economy_weather"),
    ("S&P 500", ("s&p 500", "s&p500", "sp500"), "concept", 3.4, "economy_weather"),
    ("Nasdaq", ("nasdaq",), "concept", 3.2, "economy_weather"),
    ("Dow Jones", ("dow jones",), "concept", 3.2, "economy_weather"),
    ("Silver", ("price of silver", "silver price", "silver futures", "spot silver"), "commodity", 2.8, "economy_weather"),
    ("Riemann Hypothesis", ("riemann hypothesis", "riemann"), "concept", 2.9, "science_weird_religion"),
    ("P vs NP", ("p vs np", "p=np", "p != np"), "concept", 2.8, "science_weird_religion"),
    ("Navier-Stokes", ("navier-stokes", "navier stokes"), "concept", 2.5, "science_weird_religion"),
    ("Yang-Mills", ("yang-mills", "yang mills"), "concept", 2.3, "science_weird_religion"),
    ("Hodge Conjecture", ("hodge conjecture",), "concept", 2.2, "science_weird_religion"),
    ("Birch and Swinnerton-Dyer", ("birch and swinnerton-dyer",), "concept", 2.1, "science_weird_religion"),
    ("Collatz Conjecture", ("collatz conjecture", "collatz"), "concept", 2.6, "science_weird_religion"),
    ("Millennium Prize", ("millennium prize",), "concept", 2.7, "science_weird_religion"),
    ("AGI", ("agi", "artificial general intelligence"), "concept", 3.4, "tech_ai"),
    ("World War III", ("world war iii", "world war 3", "ww3", "wwiii"), "concept", 3.6, "politics_law"),
    ("Earth Flat", ("earth flat", "earth is flat", "flat earth"), "concept", 3.2, "science_weird_religion"),
    ("Tupac", ("tupac",), "person_entertainer", 3.3, "entertainment_celebrity"),
    ("Elvis", ("elvis",), "person_entertainer", 3.4, "entertainment_celebrity"),
    ("Michael Jackson", ("michael jackson",), "person_entertainer", 3.6, "entertainment_celebrity"),
]

# Ambiguous names that need careful regex guards
_GUARDED_ALIAS_PATTERNS: dict[str, re.Pattern[str]] = {
    "apple": re.compile(
        r"(?<!big\s)\bapple(?:\s+inc\.?)?\b(?!\s+(?:pie|cider|juice|butter|sauce|trees?|orchards?|vinegar|crisp|tart))",
        re.IGNORECASE,
    ),
    "meta": re.compile(r"\bMeta\b"),  # case-sensitive so 'meta' in lowercase slang rarely false-fires
    "silver": re.compile(r"(?<!nate\s)\b(?:price of silver|silver price|silver futures|spot silver)\b", re.IGNORECASE),
    "target": re.compile(
        r"(?<!price\s)(?<!inflation\s)(?<!revenue\s)\bTarget\s+(?:corp|stock|bankrupt|store|shares|ceo)\b",
        re.IGNORECASE,
    ),
    "ford": re.compile(r"\b(?:ford motor|ford\s+(?:stock|bankrupt|ceo|ev|f-150|recall|shares))\b", re.IGNORECASE),
    "the fed": re.compile(r"\b(?:the fed|federal reserve|fomc)\b", re.IGNORECASE),
    "gasoline": re.compile(r"\b(?:gasoline|gas\s+price|price\s+of\s+gas|gallon\s+of\s+gas|regular\s+gas|avg\.?\s+gas)\b", re.IGNORECASE),
    "eggs": re.compile(r"\b(?:dozen\s+eggs|price\s+of\s+eggs|egg\s+prices?|eggs\s+(?:cost|price|above|below|over|under|hit|reach))\b", re.IGNORECASE),
    "coffee": re.compile(r"\b(?:coffee\s+prices?|price\s+of\s+coffee|cup\s+of\s+coffee)\b", re.IGNORECASE),
    "milk": re.compile(r"\b(?:gallon\s+of\s+milk|milk\s+prices?|price\s+of\s+milk)\b", re.IGNORECASE),
    "butter": re.compile(r"\b(?:butter\s+prices?|price\s+of\s+butter)\b", re.IGNORECASE),
    "beef": re.compile(r"\b(?:beef\s+prices?|price\s+of\s+beef|ground\s+beef)\b", re.IGNORECASE),
    "bread": re.compile(r"\b(?:loaf\s+of\s+bread|bread\s+prices?|price\s+of\s+bread)\b", re.IGNORECASE),
    "gold": re.compile(r"\b(?:gold\s+price|price\s+of\s+gold|gold\s+futures|spot\s+gold|gold\s+hit|gold\s+reach|gold\s+above|gold\s+below|gold\s+over)\b", re.IGNORECASE),
    "drake": re.compile(r"\bDrake\b(?!\s+(?:University|Bulldogs|Maye|London|Bell|Equation))"),
    "oasis": re.compile(r"\bOasis\b"),
    "adele": re.compile(r"\bAdele\b"),
    "bill gates": re.compile(r"\bbill\s+gates\b", re.IGNORECASE),
    "avatar": re.compile(r"\bAvatar\b(?!\s+(?:generation|mode|image))"),
    "sinners": re.compile(r"\bSinners\b"),
    "the bear": re.compile(r"\bThe\s+Bear\b"),
    "wicked": re.compile(r"\bWicked\b"),
    "amd": re.compile(r"\bAMD\b"),
    "bts": re.compile(r"\bBTS\b"),
    "sza": re.compile(r"\bSZA\b"),
    "a24": re.compile(r"\bA24\b"),
    "hbo": re.compile(r"\bHBO\b"),
    "cnn": re.compile(r"\bCNN\b"),
    "msnbc": re.compile(r"\bMSNBC\b"),
    "nasa": re.compile(r"\bNASA\b"),
    "nato": re.compile(r"\bNATO\b"),
    "agi": re.compile(r"\bAGI\b"),
    "aoc": re.compile(r"\bAOC\b"),
    "gemini": re.compile(r"\bGemini\b(?!\s+(?:Exchange|crypto|man|zodiac))"),
    "claude": re.compile(r"\bClaude\b(?!\s+(?:Monet|Debussy|Shannon|Giroux))"),
    "google": re.compile(r"\bgoogle\b", re.IGNORECASE),
    "amazon": re.compile(r"\bAmazon\b(?!\s+(?:rainforest|river|basin|jungle))"),
    "uber": re.compile(r"\bUber\b"),
    "ye west": re.compile(r"\bKanye\b|\bYe\s+(?:releases?|drops?|album|concert|tour)\b"),
}

# ---------------------------------------------------------------------------
# Explicit Geography Catalog (Cities before States so cities win)
# ---------------------------------------------------------------------------

GEO_CITIES: list[tuple[str, str, str]] = [
    ("new york city", "us:ny:nyc", "us:ny"),
    ("nyc", "us:ny:nyc", "us:ny"),
    ("big apple", "us:ny:nyc", "us:ny"),
    ("manhattan", "us:ny:nyc", "us:ny"),
    ("brooklyn", "us:ny:nyc", "us:ny"),
    ("central park", "us:ny:nyc", "us:ny"),
    ("laguardia", "us:ny:nyc", "us:ny"),
    ("jfk airport", "us:ny:nyc", "us:ny"),
    ("queens", "us:ny:nyc", "us:ny"),
    ("bronx", "us:ny:nyc", "us:ny"),
    ("staten island", "us:ny:nyc", "us:ny"),
    ("buffalo", "us:ny:buffalo", "us:ny"),
    ("los angeles", "us:ca:la", "us:ca"),
    ("l.a.", "us:ca:la", "us:ca"),
    ("san francisco", "us:ca:sf", "us:ca"),
    ("bay area", "us:ca:sf", "us:ca"),
    ("san diego", "us:ca:san_diego", "us:ca"),
    ("sacramento", "us:ca:sacramento", "us:ca"),
    ("san jose", "us:ca:sf", "us:ca"),
    ("chicago", "us:il:chicago", "us:il"),
    ("boston", "us:ma:boston", "us:ma"),
    ("seattle", "us:wa:seattle", "us:wa"),
    ("washington, d.c.", "us:dc:washington", "us:dc"),
    ("washington d.c.", "us:dc:washington", "us:dc"),
    ("washington dc", "us:dc:washington", "us:dc"),
    ("miami", "us:fl:miami", "us:fl"),
    ("tampa", "us:fl:tampa", "us:fl"),
    ("orlando", "us:fl:orlando", "us:fl"),
    ("jacksonville", "us:fl:jacksonville", "us:fl"),
    ("dallas", "us:tx:dallas", "us:tx"),
    ("houston", "us:tx:houston", "us:tx"),
    ("austin", "us:tx:austin", "us:tx"),
    ("san antonio", "us:tx:san_antonio", "us:tx"),
    ("philadelphia", "us:pa:philadelphia", "us:pa"),
    ("philly", "us:pa:philadelphia", "us:pa"),
    ("pittsburgh", "us:pa:pittsburgh", "us:pa"),
    ("atlanta", "us:ga:atlanta", "us:ga"),
    ("denver", "us:co:denver", "us:co"),
    ("phoenix", "us:az:phoenix", "us:az"),
    ("detroit", "us:mi:detroit", "us:mi"),
    ("minneapolis", "us:mn:minneapolis", "us:mn"),
    ("green bay", "us:wi:green_bay", "us:wi"),
    ("milwaukee", "us:wi:milwaukee", "us:wi"),
    ("cleveland", "us:oh:cleveland", "us:oh"),
    ("cincinnati", "us:oh:cincinnati", "us:oh"),
    ("columbus", "us:oh:columbus", "us:oh"),
    ("baltimore", "us:md:baltimore", "us:md"),
    ("kansas city", "us:mo:kansas_city", "us:mo"),
    ("st. louis", "us:mo:st_louis", "us:mo"),
    ("st louis", "us:mo:st_louis", "us:mo"),
    ("las vegas", "us:nv:las_vegas", "us:nv"),
    ("nashville", "us:tn:nashville", "us:tn"),
    ("memphis", "us:tn:memphis", "us:tn"),
    ("new orleans", "us:la:new_orleans", "us:la"),
    ("charlotte", "us:nc:charlotte", "us:nc"),
    ("raleigh", "us:nc:raleigh", "us:nc"),
    ("indianapolis", "us:in:indianapolis", "us:in"),
    ("portland", "us:or:portland", "us:or"),
    ("salt lake city", "us:ut:salt_lake_city", "us:ut"),
    ("oklahoma city", "us:ok:oklahoma_city", "us:ok"),
    ("newark", "us:nj:newark", "us:nj"),
    ("toronto", "ca:on:toronto", "ca:on"),
    ("montreal", "ca:qc:montreal", "ca:qc"),
    ("vancouver", "ca:bc:vancouver", "ca:bc"),
    ("calgary", "ca:ab:calgary", "ca:ab"),
    ("edmonton", "ca:ab:edmonton", "ca:ab"),
    ("ottawa", "ca:on:ottawa", "ca:on"),
    ("winnipeg", "ca:mb:winnipeg", "ca:mb"),
]

GEO_STATES: list[tuple[str, str]] = [
    ("california", "us:ca"),
    ("new york", "us:ny"),
    ("texas", "us:tx"),
    ("florida", "us:fl"),
    ("minnesota", "us:mn"),
    ("utah", "us:ut"),
    ("ohio", "us:oh"),
    ("pennsylvania", "us:pa"),
    ("michigan", "us:mi"),
    ("georgia", "us:ga"),
    ("illinois", "us:il"),
    ("virginia", "us:va"),
    ("massachusetts", "us:ma"),
    ("colorado", "us:co"),
    ("arizona", "us:az"),
    ("wisconsin", "us:wi"),
    ("oregon", "us:or"),
    ("tennessee", "us:tn"),
    ("nevada", "us:nv"),
    ("north carolina", "us:nc"),
    ("new jersey", "us:nj"),
    ("indiana", "us:in"),
    ("missouri", "us:mo"),
    ("maryland", "us:md"),
    ("louisiana", "us:la"),
    ("oklahoma", "us:ok"),
    ("kansas", "us:ks"),
    ("south carolina", "us:sc"),
    ("alabama", "us:al"),
    ("kentucky", "us:ky"),
    ("connecticut", "us:ct"),
    ("iowa", "us:ia"),
    ("new hampshire", "us:nh"),
    ("new mexico", "us:nm"),
    ("maine", "us:me"),
    ("montana", "us:mt"),
    ("idaho", "us:id"),
    ("west virginia", "us:wv"),
    ("alaska", "us:ak"),
    ("hawaii", "us:hi"),
]

# Precompile team and entity regexes sorted longest alias first.
_COMPILED_TEAMS: list[tuple[re.Pattern[str], str, str, str, str]] = []
for _canon, _aliases, _geo, _state, _league in sorted(
    PRO_TEAMS, key=lambda x: -max(len(a) for a in x[1])
):
    for _al in sorted(_aliases, key=len, reverse=True):
        _pat = re.compile(rf"\b{re.escape(_al)}\b", re.IGNORECASE)
        _COMPILED_TEAMS.append((_pat, _canon, _geo, _state, _league))

_COMPILED_CONTEXT_TEAMS: list[tuple[re.Pattern[str], str, str, str, str]] = []
for _canon, _aliases, _geo, _state, _league in CONTEXT_ONLY_TEAMS:
    for _al in _aliases:
        _pat = re.compile(rf"\b{re.escape(_al)}\b", re.IGNORECASE)
        _COMPILED_CONTEXT_TEAMS.append((_pat, _canon, _geo, _state, _league))

_COMPILED_ENTITIES: list[tuple[re.Pattern[str], str, str, float, str]] = []
for _canon, _aliases, _etype, _fam, _macro in sorted(
    NAMED_ENTITIES, key=lambda x: -max(len(a) for a in x[1])
):
    for _al in sorted(_aliases, key=len, reverse=True):
        _al_l = _al.lower()
        if _al_l in _GUARDED_ALIAS_PATTERNS:
            _pat = _GUARDED_ALIAS_PATTERNS[_al_l]
        else:
            _pat = re.compile(rf"\b{re.escape(_al)}\b", re.IGNORECASE)
        _COMPILED_ENTITIES.append((_pat, _canon, _etype, _fam, _macro))

_PERSON_HOMONYM_CITIES = frozenset({
    "austin", "charlotte", "orlando", "phoenix", "dallas", "houston", "jackson", "madison",
})

_GEO_CITY_PATTERNS: list[tuple[re.Pattern[str], str, str, str]] = []
for _name, _anchor, _state in sorted(GEO_CITIES, key=lambda x: -len(x[0])):
    if _name == "buffalo":
        _p = re.compile(r"\bbuffalo\b(?!\s+(?:wings?|sauce|chicken|bill\b|wild\b|trace))", re.IGNORECASE)
    elif _name == "miami":
        _p = re.compile(r"\bmiami\b(?!\s*\(?\s*oh(?:io)?\s*\)?)", re.IGNORECASE)
    elif _name == "queens":
        _p = re.compile(r"\bQueens\b(?!\s+(?:Gambit|English|College|Guard|Park))")
    elif _name in _PERSON_HOMONYM_CITIES:
        _p = re.compile(
            rf"(?:\b(?:in|at|of|near|to|from)\s+{re.escape(_name)}\b|"
            rf"\b{re.escape(_name)}\s*(?:,\s*[A-Z]{{2}}\b|\s+(?:texas|north\s+carolina|florida|arizona|mayor|city|weather|snow|rain|temp|temperature|airport|metro|police|council|fc)\b)|"
            rf"^{re.escape(_name)}\s+(?:mayor|weather|high|low|snow|temp|city)\b)",
            re.IGNORECASE,
        )
    else:
        _p = re.compile(rf"\b{re.escape(_name)}\b", re.IGNORECASE)
    _GEO_CITY_PATTERNS.append((_p, _name, _anchor, _state))

_GEO_STATE_PATTERNS: list[tuple[re.Pattern[str], str, str]] = []
for _name, _state in sorted(GEO_STATES, key=lambda x: -len(x[0])):
    if _name == "virginia":
        _p = re.compile(r"(?<!west\s)\bvirginia\b", re.IGNORECASE)
    elif _name == "kansas":
        _p = re.compile(r"\bkansas\b(?!\s+city)", re.IGNORECASE)
    elif _name == "new york":
        _p = re.compile(r"\bnew york\b(?!\s+(?:city|times|post|stock|mets|yankees|knicks|giants|jets|rangers|islanders))", re.IGNORECASE)
    elif _name == "georgia":
        _p = re.compile(r"\bgeorgia\b(?!\s+(?:republic|country|tbilisi))", re.IGNORECASE)
    elif _name == "washington":
        _p = re.compile(r"(?<!george\s)\bwashington\b(?!\s+(?:commanders|capitals|nationals|wizards|spirit|mystics|state|huskies|post))", re.IGNORECASE)
    else:
        _p = re.compile(rf"\b{re.escape(_name)}\b", re.IGNORECASE)
    _GEO_STATE_PATTERNS.append((_p, _name, _state))

# ---------------------------------------------------------------------------
# Sports / Predicate / Domain Regexes
# ---------------------------------------------------------------------------

_SPORTS_CONTEXT_RE = re.compile(
    r"\b(?:nfl|nba|mlb|nhl|super bowl|afc|nfc|world series|stanley cup|nba finals|"
    r"playoffs?|postseason|division|conference|championship|mvp|cy young|heisman|"
    r"touchdowns?|home runs?|points|rebounds?|assists?|strikeouts?|yards|goals|"
    r"draft|season|coach|quarterback|qb|roster|trade|seeded|seed|win the|wins the|"
    r"finish first|win\s+\d+\+?\s+games)\b",
    re.IGNORECASE,
)

_DC_WEATHER_OR_GOV_RE = re.compile(
    r"(?<!george\s)\bwashington(?:\s*,?\s*d\.?c\.?)\b",
    re.IGNORECASE,
)

# Ordered predicate patterns: (predicate_family, regex, life_domain, polarity, macro_hint_or_none)
PREDICATE_RULES: list[tuple[str, re.Pattern[str], str, int, Optional[str]]] = [
    # 12 Founder Families
    (
        "company_bankruptcy_distress",
        re.compile(r"\b(?:bankrupt(?:cy)?|chapter\s*11|chapter\s*7|default(?:s|ed)?\s+on|credit\s+downgrade|junk\s+rating|insolvent|delist(?:ed|ing)?|file\s+for\s+bankruptcy)\b", re.IGNORECASE),
        "financial_ruin",
        -1,
        None,
    ),
    (
        "super_bowl_halftime_performer",
        re.compile(r"\b(?:halftime\s+show|super\s+bowl\s+halftime|perform\s+at\s+(?:the\s+)?super\s+bowl)\b", re.IGNORECASE),
        "career_award",
        1,
        "entertainment_celebrity",
    ),
    (
        "time_person_of_year",
        re.compile(r"\b(?:time\s+person\s+of\s+the\s+year|time'?s\s+person\s+of\s+the\s+year|person\s+of\s+the\s+year)\b", re.IGNORECASE),
        "career_award",
        1,
        "entertainment_celebrity",
    ),
    (
        "math_conjecture_solved",
        re.compile(r"\b(?:conjecture|millennium\s+prize|riemann\s+hypothesis|navier[\s-]stokes|p\s*vs\.?\s*np|yang[\s-]mills|hodge\s+conjecture|birch\s+and\s+swinnerton|collatz|theorem\s+proved|math\s+problem\s+solved|solved\s+before)\b", re.IGNORECASE),
        "science_weird_tail",
        1,
        "science_weird_religion",
    ),
    (
        "artist_auction_record",
        re.compile(r"\b(?:auction\s+record|record\s+at\s+auction|sotheby'?s|christie'?s|sell\s+at\s+auction)\b", re.IGNORECASE),
        "career_award",
        1,
        "entertainment_celebrity",
    ),
    (
        "celebrity_engagement",
        re.compile(r"\b(?:get\s+engaged|engaged\s+(?:to|in|before|by)(?!\s+q[1-4]\b)|engagement|propose\s+to|marry|get\s+married|wedding)\b", re.IGNORECASE),
        "romance_family",
        1,
        "entertainment_celebrity",
    ),
    (
        "celebrity_pregnancy",
        re.compile(r"\b(?:pregnant|pregnancy|have\s+a\s+baby|expecting\s+a\s+baby|give\s+birth|announce\s+pregnancy)\b", re.IGNORECASE),
        "romance_family",
        1,
        "entertainment_celebrity",
    ),
    (
        "album_release",
        re.compile(r"\b(?:release\s+(?:an?|new|their|his|her|studio)\s+album|drop\s+(?:an?|new)\s+album|new\s+studio\s+album|next\s+album\s+release|album\s+out\s+before|release\s+.*album)\b", re.IGNORECASE),
        "product_launch",
        1,
        "entertainment_celebrity",
    ),
    (
        "movie_or_game_delay",
        re.compile(r"\b(?:delayed|postponed|pushed\s+back|release\s+date\s+moved|delay\s+until|delay\s+to)\b", re.IGNORECASE),
        "creative_delay",
        -1,
        "entertainment_celebrity",
    ),
    (
        "presidential_campaign_launch",
        re.compile(r"\b(?:run\s+for\s+president|announce\s+(?:a\s+)?presidential\s+campaign|enter\s+(?:the\s+)?(?:2028\s+)?presidential\s+race|declare\s+(?:presidential\s+)?candidacy|file\s+to\s+run\s+for\s+president)\b", re.IGNORECASE),
        "policy_law",
        1,
        "politics_law",
    ),
    (
        "company_acquisition",
        re.compile(r"\b(?:acquire(?:s|d)?|acquisition|buyout|merge\s+with|bought\s+by|takeover|purchased\s+by)\b", re.IGNORECASE),
        "corporate_deal",
        1,
        None,
    ),
    (
        "athlete_retirement",
        re.compile(r"\b(?:retire(?:s|ment|d)?|hang\s+up\s+(?:his|her|their)\s+cleats|announce\s+retirement|final\s+season)\b", re.IGNORECASE),
        "career_exit",
        -1,
        "sports",
    ),
    (
        "award_win",
        re.compile(r"\b(?:oscar|academy\s+award|grammy|emmy|golden\s+globe|bafta|sag\s+award|actor\s+award|tony\s+award|nobel\s+prize|pulitzer|heisman|mvp|cy\s+young|ballon\s+d'?or|rookie\s+of\s+the\s+year|defensive\s+player\s+of\s+the\s+year|coach\s+of\s+the\s+year|best\s+picture|best\s+actor|best\s+actress|album\s+of\s+the\s+year)\b", re.IGNORECASE),
        "career_award",
        1,
        None,
    ),
    # Emergent Templates
    (
        "ipo_listing",
        re.compile(r"\b(?:ipo|initial\s+public\s+offering|go\s+public|direct\s+listing|list\s+on\s+(?:nyse|nasdaq))\b", re.IGNORECASE),
        "corporate_deal",
        1,
        "tech_ai",
    ),
    (
        "ceo_or_coach_exit",
        re.compile(r"\b(?:fired|step\s+down|resign(?:s|ed)?|out\s+as\s+(?:ceo|head\s+coach|coach|manager|speaker|chair|president)|leave\s+(?:the\s+)?(?:ceo|coach)|ousted|replaced\s+as|sacked)\b", re.IGNORECASE),
        "career_exit",
        -1,
        None,
    ),
    (
        "box_office_milestone",
        re.compile(r"\b(?:box\s+office|opening\s+weekend|highest[\s-]grossing|gross\s+(?:over|more\s+than|\$))\b", re.IGNORECASE),
        "product_launch",
        1,
        "entertainment_celebrity",
    ),
    (
        "space_mission",
        re.compile(r"\b(?:mars|moon\s+landing|lunar|artemis|starship|orbital|orbit|space\s+walk|launch\s+to\s+space|rocket\s+launch)\b", re.IGNORECASE),
        "science_weird_tail",
        1,
        "science_weird_religion",
    ),
    (
        "fed_rate_move",
        re.compile(r"\b(?:fed\s+(?:cut|cuts|hike|hikes|rate|rates)|interest\s+rate|rate\s+cut|rate\s+hike|basis\s+points|\bbps\b|fomc\s+decision|federal\s+reserve\s+(?:cut|hike|hold))\b", re.IGNORECASE),
        "policy_law",
        0,
        "economy_weather",
    ),
    (
        "ai_model_leader",
        re.compile(r"\b(?:best\s+ai|top\s+ai|ai\s+model|#1\s+model|chatbot\s+arena|lmarena|swe[\s-]bench|agi|superintelligence|frontier\s+model)\b", re.IGNORECASE),
        "product_launch",
        1,
        "tech_ai",
    ),
    (
        "religion_or_absurd_tail",
        re.compile(r"\b(?:jesus\s+christ|second\s+coming|rapture|aliens?\s+exist|extraterrestrial|ufo\s+confirmed|earth\s+flat|flat\s+earth|time\s+travel|bigfoot|loch\s+ness|zombie|asteroid\s+hits?|tupac\s+alive|elvis\s+alive|satoshi\s+nakamoto|world\s+war\s+(?:iii|3)|nuclear\s+weapon\s+used)\b", re.IGNORECASE),
        "science_weird_tail",
        0,
        "science_weird_religion",
    ),
    (
        "city_snow_or_temp",
        re.compile(r"\b(?:snow|white\s+christmas|snowfall|inches\s+of\s+snow|blizzard|high\s+temp(?:erature)?|low\s+temp(?:erature)?|record\s+heat|heat\s+wave|hurricane|tornado|earthquake|rainfall|degrees|°f)\b", re.IGNORECASE),
        "weather_nature",
        0,
        "economy_weather",
    ),
    (
        "consumer_price_threshold",
        re.compile(r"\b(?:gas(?:oline)?\s+price|price\s+of\s+gas|gallon\s+of\s+gas|ground\s+beef|dozen\s+eggs|egg\s+price|price\s+of\s+eggs|coffee\s+price|milk\s+price|butter\s+price|beef\s+price|bread\s+price|mortgage\s+rate|median\s+home|average\s+rent|median\s+rent|groceries|cpi|inflation)\b", re.IGNORECASE),
        "consumer_price",
        0,
        "economy_weather",
    ),
    (
        "tax_or_bill_passed",
        re.compile(r"\b(?:billionaire\s+tax|wealth\s+tax|tariff|ban\s+tiktok|pass(?:es|ed)?\s+(?:the\s+)?(?:bill|act|law|tax|legislation)|sign(?:s|ed)?\s+into\s+law|repeal|legalize|ballot\s+measure|proposition\s+\d+|prop\s+\d+|impeach|indict(?:ed|ment)?|convicted|arrested|pardoned|pardon)\b", re.IGNORECASE),
        "policy_law",
        0,
        "politics_law",
    ),
    (
        "championship_winner",
        re.compile(r"\b(?:win\s+(?:the\s+)?(?:super\s+bowl|world\s+series|stanley\s+cup|nba\s+finals|nba\s+championship|championship|title|afc|nfc|al\s+pennant|nl\s+pennant|eastern\s+conference|western\s+conference|march\s+madness|ncaa\s+tournament|world\s+cup|champions\s+league|premier\s+league|masters|wimbledon|us\s+open|french\s+open|australian\s+open|f1\s+championship|constructors|drivers'?)|champions?\s+of)\b", re.IGNORECASE),
        "sports_milestone",
        1,
        "sports",
    ),
    (
        "playoff_qualification",
        re.compile(r"\b(?:make\s+(?:the\s+)?playoffs?|qualify\s+for\s+(?:the\s+)?playoffs?|reach\s+(?:the\s+)?postseason|win\s+(?:the\s+)?division|clinch\s+(?:a\s+)?playoff|miss\s+(?:the\s+)?playoffs?|win\s+\d+\+?\s+games)\b", re.IGNORECASE),
        "sports_milestone",
        1,
        "sports",
    ),
    (
        "sports_player_milestone",
        re.compile(r"\b(?:touchdowns?|home\s+runs?|rushing\s+yards|passing\s+yards|receiving\s+yards|strikeouts?|rebounds?|assists?|triple[\s-]double|all[\s-]star|pro\s+bowl|hall\s+of\s+fame|break\s+.*record|lead\s+the\s+(?:nfl|nba|mlb|nhl|league))\b", re.IGNORECASE),
        "sports_perf",
        1,
        "sports",
    ),
]

_NEG_POLARITY_RE = re.compile(
    r"\b(?:bankrupt|default|downgrade|delay|delayed|postponed|cancel(?:led|ed)?|"
    r"fired|resign|step\s+down|shut\s+down|crash|recession|impeach|arrest|indict|"
    r"convict|divorce|break\s+up|split|miss\s+the\s+playoffs?|lose|fail|drop\s+below|"
    r"fall\s+below|below\s+\$|decline|collapse|banned|ban\s+on|recall|layoff|ousted)\b",
    re.IGNORECASE,
)

_POS_POLARITY_RE = re.compile(
    r"\b(?:win|wins|winner|champion|oscar|grammy|emmy|gold\s+medal|#1|number\s+one|"
    r"release|launch|milestone|record|engaged|engagement|marry|wedding|pregnant|"
    r"ipo|go\s+public|solve|solved|proved|pass(?:ed)?|legalize|approve|record\s+high|"
    r"all[\s-]time\s+high|surpass|exceed|top|clinch)\b",
    re.IGNORECASE,
)

# Leading proper-noun fallback guard
_STOP_SUBJECTS = {
    "the", "will", "what", "who", "when", "where", "which", "how", "is", "are",
    "can", "does", "do", "did", "in", "by", "on", "before", "after", "next",
    "first", "new", "any", "more", "less", "over", "under", "total", "average",
    "median", "number", "price", "rate", "snow", "rain", "temperature", "high",
    "low", "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december", "federal",
    "national", "global", "world", "american", "united", "us", "u.s.", "another",
    "either", "both", "some", "many", "most", "there", "this", "that", "it",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "stock", "market", "game", "match", "race", "series", "season", "week", "day",
    "year", "month", "quarter", "annual", "daily", "monthly", "weekly", "white",
}

_FALLBACK_WILL_RE = re.compile(
    r"^(?:Will\s+(?:the\s+)?)([A-Z][A-Za-z0-9'.&\-\s]{1,42}?)(?:\s+(?:win|be|get|have|make|go|hit|reach|break|release|drop|launch|announce|file|declare|run|retire|become|sell|buy|acquire|merge|pass|sign|ban|cut|hike|raise|lower|fall|rise|exceed|surpass|top|lead|miss|lose|score|throw|rush|finish|earn|gross|receive|propose|marry|divorce|step|resign|leave|join|visit|meet|confirm|prove|solve|delay|postpone|cancel|shut|close|open|list|ipo|host|perform|head|headline|default|collapse|crash|say|post|tweet|name|nominate|endorse|impeach|indict|arrest|pardon|survive|return|come|appear|star|direct|play|trade|draft|beat|defeat|sweep|outperform|cost|trade)\b)"
)

_FALLBACK_DASH_RE = re.compile(r"^([A-Z][A-Za-z0-9'.&\-\s]{1,38}?)\s+[—–-]\s+\S")

# Penalty regexes for familiarity_score
_PENALTY_OBSCURE_LEAGUE_RE = re.compile(
    r"\b(?:fcs|d2|d3|naia|challenger|itf|future\s+league|e-?sports|valorant|league\s+of\s+legends|"
    r"dota|cs2|cs:go|counter[\s-]strike|rocket\s+league|overwatch|call\s+of\s+duty\s+league|"
    r"khl|ahl|echl|ohl|whl|qmjhl|usl|mls\s+next|nwsl\s+reserve|wnbl|eurocup|vtb|cblol|lck|lpl|"
    r"korean\s+baseball|kbo|npb|cpbl|liiga|shl|del\s+hockey|ncaa\s+div(?:ision)?\s*(?:ii|iii)|"
    r"table\s+tennis|darts|snooker|badminton|handball|water\s+polo|rugby\s+league|kabaddi|"
    r"cricket\s+t10|ecuador|bolivia|paraguay|venezuela|uzbekistan|kazakhstan|belarus|"
    r"serbia\s+liga|turkish\s+2nd|greek\s+super\s+league\s+2|primera\s+b|segunda\s+b)\b",
    re.IGNORECASE,
)

_PENALTY_TECHNICAL_RE = re.compile(
    r"\b(?:h100|h200|b200|gb200|gpu\s+rental|rental\s+price|compute\s+price|per\s+gpu|"
    r"per\s+million\s+tokens|benchmark\s+score|mmlu|gpqa|humaneval|hle\s+score|arc[\s-]agi|"
    r"swe[\s-]bench\s+verified|livebench|aime\s+202\d|frontiermath|epoch\s+ai|"
    r"rotten\s+tomatoes\s+score|metacritic|cinemascore|tmdb|imdb\s+rating|"
    r"polymarket\s+volume|kalshi\s+volume|open\s+interest|implied\s+volatility|"
    r"eps\s+estimate|gaap\s+revenue|ebitda|arr\s+>\s*|margin\s+above|basis\s+spread|"
    r"yield\s+spread|treasury\s+auction|repo\s+rate|sofr|libor|pmi\s+index|"
    r"non[\s-]farm\s+payrolls|core\s+pce|headline\s+pce|jolts|ism\s+manufacturing|"
    r"initial\s+jobless\s+claims|housing\s+starts|durable\s+goods|retail\s+sales\s+mom|"
    r"district\s+\d+|ward\s+\d+|precinct|county\s+commissioner|school\s+board|"
    r"city\s+council\s+district|state\s+assembly|state\s+senate\s+district|"
    r"mayor\s+of\s+(?!new york|nyc|los angeles|chicago|san francisco|miami|boston|seattle|austin|dallas|houston|detroit|philadelphia|atlanta|denver|phoenix|washington))\b",
    re.IGNORECASE,
)

_PENALTY_DAILY_WEATHER_RE = re.compile(
    r"\b(?:daily\s+high|high\s+temperature\s+in\s+.+\s+on\s+[a-z]+\s+\d+|"
    r"max(?:imum)?\s+temp(?:erature)?\s+(?:in|at)\s+.+\s+on\s+|"
    r"lowest\s+temp(?:erature)?\s+(?:in|at)\s+.+\s+on\s+|"
    r"temperature\s+be\s+(?:between|above|below|over|under)\s+\d+(?:\.\d+)?\s*°?\s*[fc]\s+on)\b",
    re.IGNORECASE,
)

# Salient number extraction regexes
_UNIT_PRICE_RE = re.compile(
    r"\$\s*(\d+(?:\.\d+)?)\s*(?:/|\s+per\s+|\s+a\s+|\s+an\s+)"
    r"(gallon|gal|pound|lb|lbs|dozen|doz|cup|box|loaf|ounce|oz|quart|pint|liter|kg)\b",
    re.IGNORECASE,
)

_MAJOR_USD_RE = re.compile(
    r"\$\s*(\d+(?:\.\d+)?)\s*(trillion|t|billion|b|million|m)\b",
    re.IGNORECASE,
)

_PLAIN_USD_RE = re.compile(
    r"\$\s*(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\b(?!\s*(?:trillion|billion|million|t|b|m)\b)",
    re.IGNORECASE,
)

_COUNT_UNIT_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*\+?\s*"
    r"(touchdowns?|tds?|home\s+runs?|hrs?|points?|pts?|goals?|assists?|rebounds?|"
    r"strikeouts?|yards?|wins?|games?|oscars?|grammys?|emmys?|medals?|seats?|"
    r"basis\s+points|bps|rate\s+cuts?|inches?|degrees?|°f|°c|million|billion|trillion)\b",
    re.IGNORECASE,
)

_PCT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")

_SEQUEL_NUM_RE = re.compile(
    r"\b(?:gta|grand\s+theft\s+auto|switch|playstation|ps|iphone|shrek|toy\s+story|frozen|"
    r"zootopia|dune|avatar|part|season|chapter|episode|phase|volume|vol|round|game|week|"
    r"district|ward|prop(?:osition)?|q|formula|f)\s*[:.]?\s*\d+\b",
    re.IGNORECASE,
)

_YEAR_DATE_RE = re.compile(
    r"\b(?:(?:19|20)\d{2}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2})\b",
    re.IGNORECASE,
)

_SPREAD_LINE_RE = re.compile(r"[+-]\d+\.5\b|\b\d{2,3}\.5\b")


def _load_fun_markets(repo_root: Path) -> tuple[set[int], set[str]]:
    """Gently load curated fun_markets.json if present."""
    path = repo_root / "backend" / "data" / "discover" / "fun_markets.json"
    if not path.exists():
        return set(), set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        mids: set[int] = set()
        titles: set[str] = set()
        for k, entry in (data.get("markets") or {}).items():
            try:
                mids.add(int(k))
            except ValueError:
                pass
            if isinstance(entry, dict):
                mid = entry.get("market_id")
                if mid is not None:
                    try:
                        mids.add(int(mid))
                    except (TypeError, ValueError):
                        pass
                t = entry.get("title")
                if isinstance(t, str) and t.strip():
                    titles.add(t.strip().lower())
        return mids, titles
    except Exception:
        return set(), set()


def _is_round_human_number(val: float) -> bool:
    if val <= 0:
        return False
    if abs(val - round(val)) > 1e-6:
        return False
    ival = int(round(val))
    if ival in {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 20, 25, 30, 40, 50, 60, 75, 100, 150, 200, 250, 300, 400, 500, 1000}:
        return True
    if ival >= 1000 and ival % 500 == 0:
        return True
    if ival >= 100 and ival % 50 == 0:
        return True
    return ival % 10 == 0


def extract_salient_number(text: str) -> tuple[Optional[float], Optional[str], float]:
    """Return (salient_number, salient_unit, is_arbitrary_line)."""
    # Strip dates/years and sequel/chapter labels so they never masquerade as salient milestones.
    cleaned = _YEAR_DATE_RE.sub(" ", text)
    cleaned = _SEQUEL_NUM_RE.sub(" ", cleaned)

    # 1. Per-unit retail prices ($5/gal, $5/lb, $5/dozen, etc.)
    m = _UNIT_PRICE_RE.search(cleaned)
    if m:
        val = float(m.group(1))
        arb = 1.5 if _is_round_human_number(val) else 3.5
        return val, "usd_per_unit", arb

    # 2. Major USD milestones ($1T, $100B, $500M)
    m = _MAJOR_USD_RE.search(cleaned)
    if m:
        raw_val = float(m.group(1))
        suffix = m.group(2).lower()
        if suffix in ("trillion", "t"):
            val = raw_val * 1_000_000_000_000.0
        elif suffix in ("billion", "b"):
            val = raw_val * 1_000_000_000.0
        else:
            val = raw_val * 1_000_000.0
        is_round = abs(raw_val - round(raw_val)) < 1e-6 and (
            int(round(raw_val)) in {1, 2, 3, 4, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000}
            or int(round(raw_val)) % 100 == 0
        )
        return val, "usd_major_milestone", 1.5 if is_round else 3.5

    # 3. Plain USD prices (e.g. $5 gas, $100 oil, $5,000 gold, $1000)
    m = _PLAIN_USD_RE.search(cleaned)
    if m:
        val = float(m.group(1).replace(",", ""))
        if 1.0 <= val <= 1_000_000.0:
            # Everyday single-digit grocery/gas thresholds normalize with usd_per_unit when context fits.
            if val <= 20.0 and re.search(r"\b(?:gas|gasoline|beef|egg|eggs|coffee|milk|butter|bread|gallon|pound|dozen|loaf|cup)\b", text, re.IGNORECASE):
                return val, "usd_per_unit", 1.5 if _is_round_human_number(val) else 3.5
            return val, "usd_price", 1.5 if _is_round_human_number(val) else 3.5

    # 4. Human counts / sports / awards / weather / bps
    m = _COUNT_UNIT_RE.search(cleaned)
    if m:
        val = float(m.group(1))
        unit_raw = m.group(2).lower()
        if unit_raw.startswith(("touchdown", "td")):
            unit = "touchdowns"
        elif unit_raw.startswith(("home run", "hr")):
            unit = "home_runs"
        elif unit_raw.startswith(("point", "pt")):
            unit = "points"
        elif unit_raw.startswith("goal"):
            unit = "goals"
        elif unit_raw.startswith("oscar"):
            unit = "oscars"
        elif unit_raw.startswith("grammy"):
            unit = "grammys"
        elif unit_raw.startswith("emmy"):
            unit = "emmys"
        elif unit_raw.startswith("win") or unit_raw.startswith("game"):
            unit = "games_won"
        elif unit_raw.startswith(("inch",)):
            unit = "inches"
        elif unit_raw.startswith(("degree", "°")):
            unit = "degrees"
        elif unit_raw.startswith(("basis", "bps")):
            unit = "bps"
        elif unit_raw.startswith("rate cut"):
            unit = "rate_cuts"
        elif unit_raw.startswith("seat"):
            unit = "seats"
        else:
            unit = "count_milestone"
        # Reject half-point sports betting totals/spreads
        if _SPREAD_LINE_RE.search(m.group(1)) and unit in ("points", "goals", "games_won", "count_milestone"):
            return None, None, 3.5
        arb = 1.5 if _is_round_human_number(val) else 3.5
        return val, unit, arb

    # 5. Decimal percentage threshold (usually arbitrary line)
    m = _PCT_RE.search(cleaned)
    if m:
        val = float(m.group(1))
        if abs(val - round(val)) > 1e-6:
            return val, "percent", 3.5
        if int(round(val)) in {1, 2, 3, 4, 5, 10, 20, 25, 30, 40, 50, 60, 75, 80, 90, 100}:
            return val, "percent", 1.5
        return val, "percent", 3.5

    return None, None, 0.0


def _horizon_bucket(days_to_resolution: Optional[float]) -> str:
    if days_to_resolution is None:
        return "unknown"
    if days_to_resolution <= 1.5:
        return "intraday"
    if days_to_resolution <= 8.0:
        return "week"
    if days_to_resolution <= 35.0:
        return "month"
    if days_to_resolution <= 110.0:
        return "quarter"
    if days_to_resolution <= 400.0:
        return "year"
    return "multi_year"


_SPORT_LLM_CATEGORIES = frozenset({
    "sports", "sport", "nfl", "nba", "mlb", "nhl", "mls", "wnba", "ufc", "mma",
    "boxing", "tennis", "golf", "soccer", "basketball", "football", "baseball",
    "hockey", "icehockey", "motorsport", "f1", "nascar", "cricket", "rugby",
    "olympics", "esports", "chess", "athletics", "college_football",
    "college_basketball", "ncaaf", "ncaab",
})

_SPORT_LLM_PREFIXES = (
    "americanfootball_", "basketball_", "baseball_", "icehockey_", "soccer_",
    "mma_", "tennis_", "golf_", "boxing_", "cricket_", "rugby_", "motorsport_",
    "aussierules_",
)


def _is_sport_category_value(cat: Optional[str]) -> bool:
    if not cat:
        return False
    low = cat.strip().lower()
    return (low in _SPORT_LLM_CATEGORIES) or low.startswith(_SPORT_LLM_PREFIXES)


_COLLEGE_OR_NONPRO_RE = re.compile(
    r"\(\s*[MW]\s*\)|\b(?:ncaa|college|university|women'?s|lady|state\s+university|"
    r"auburn|clemson|lsu|missouri|memphis\s+tigers|south\s+florida|usf|tulsa|baylor|"
    r"gonzaga|duke|kentucky|kansas\s+jayhawks|villanova|uconn|purdue|houston\s+cougars|"
    r"byu|texas\s+tech|tcu|smu|ucf|fau|fiu|uab|utsa|utep|unlv|usc|ucla|stanford|"
    r"oregon\s+ducks|washington\s+huskies|michigan\s+state|ohio\s+state|penn\s+state|"
    r"florida\s+state|iowa\s+state|oklahoma\s+state|kansas\s+state|mississippi\s+state|"
    r"nc\s+state|arizona\s+state|colorado\s+state|boise\s+state|fresno\s+state|"
    r"san\s+diego\s+state|utah\s+state)\b",
    re.IGNORECASE,
)


def _extract_entities_and_geo(
    text: str, category: str, llm_sport_category: str
) -> tuple[Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], float, Optional[str]]:
    """Return (primary_entity, primary_type, secondary_entity, geo_anchor, geo_state, entity_fam, macro_hint)."""
    sports_ctx = bool(
        _is_sport_category_value(llm_sport_category)
        or _is_sport_category_value(category)
        or _SPORTS_CONTEXT_RE.search(text)
    )
    is_college_or_nonpro = bool(_COLLEGE_OR_NONPRO_RE.search(text))

    found: list[tuple[int, str, str, float, str, Optional[str], Optional[str]]] = []
    seen_canons: set[str] = set()

    # 1. Unambiguous pro teams (give geo bridge automatically!)
    for pat, canon, geo, state, _league in _COMPILED_TEAMS:
        m = pat.search(text)
        if m and canon not in seen_canons:
            seen_canons.add(canon)
            found.append((m.start(), canon, "sports_team", 3.2, "sports", geo, state))

    # 2. Named entities (people, companies, movies, commodities, concepts)
    for pat, canon, etype, fam, macro in _COMPILED_ENTITIES:
        m = pat.search(text)
        if m and canon not in seen_canons:
            seen_canons.add(canon)
            found.append((m.start(), canon, etype, fam, macro, None, None))

    # 3. Context-only pro team mascots (only when sports_ctx is true and NOT college/women's)
    if sports_ctx and not is_college_or_nonpro:
        for pat, canon, geo, state, _league in _COMPILED_CONTEXT_TEAMS:
            m = pat.search(text)
            if m and canon not in seen_canons:
                # Reject if immediately preceded by a capitalized word not in the pro team's canonical name
                prefix = text[: m.start()].rstrip()
                pm = re.search(r"([A-Z][a-z]+)$", prefix)
                if pm:
                    prev_word = pm.group(1)
                    if prev_word.lower() not in {"the", "will", "for", "and", "or", "vs", "at", "in", "by", "on", "can", "does", "is", "are", "if", "beat", "beats", "over", "under"} and prev_word.lower() not in canon.lower():
                        continue
                seen_canons.add(canon)
                found.append((m.start(), canon, "sports_team", 3.1, "sports", geo, state))

    # Sort by first appearance in text so the grammatical subject is primary.
    found.sort(key=lambda x: x[0])

    primary_entity: Optional[str] = None
    primary_type: Optional[str] = None
    secondary_entity: Optional[str] = None
    geo_anchor: Optional[str] = None
    geo_state: Optional[str] = None
    entity_fam = 1.6
    macro_hint: Optional[str] = None

    if found:
        _, primary_entity, primary_type, entity_fam, macro_hint, geo_anchor, geo_state = found[0]
        if len(found) >= 2:
            secondary_entity = found[1][1]
            if geo_anchor is None and found[1][5] is not None:
                geo_anchor = found[1][5]
                geo_state = found[1][6]

    # 4. Fallback leading proper-noun subject
    if primary_entity is None:
        cand: Optional[str] = None
        m = _FALLBACK_WILL_RE.search(text)
        if m:
            cand = m.group(1).strip(" ,.;:!?\"'")
        else:
            m = _FALLBACK_DASH_RE.search(text)
            if m:
                cand = m.group(1).strip(" ,.;:!?\"'")
        if cand:
            words = cand.split()
            first_low = words[0].lower().strip(".,")
            if (
                2 <= len(cand) <= 44
                and len(words) <= 5
                and first_low not in _STOP_SUBJECTS
                and not cand[0].isdigit()
            ):
                # Reject obvious place-only subjects if we'll capture them as geo
                primary_entity = cand
                primary_type = "sports_team" if sports_ctx else "concept"
                entity_fam = 1.7

    # 5. Explicit geo anchor / state (if not already bridged from team)
    # Guard against George Washington / Washington teams polluting DC weather.
    if geo_anchor is None:
        for pat, _name, anchor, state in _GEO_CITY_PATTERNS:
            if pat.search(text):
                geo_anchor = anchor
                geo_state = state
                break

    if geo_anchor is None and _DC_WEATHER_OR_GOV_RE.search(text):
        geo_anchor = "us:dc:washington"
        geo_state = "us:dc"

    if geo_state is None:
        for pat, _name, state in _GEO_STATE_PATTERNS:
            if pat.search(text):
                geo_state = state
                if geo_anchor is None:
                    geo_anchor = state
                break

    # Normalize city-level DC/state safety if primary_entity was George Washington
    if primary_entity == "George Washington" and not _DC_WEATHER_OR_GOV_RE.search(text):
        geo_anchor = None
        geo_state = None

    return primary_entity, primary_type, secondary_entity, geo_anchor, geo_state, entity_fam, macro_hint


def _extract_predicate(
    text: str,
    primary_type: Optional[str],
    category: str,
    llm_sport_category: str,
) -> tuple[str, str, int, Optional[str]]:
    for pred, pat, life_dom, pol, macro_hint in PREDICATE_RULES:
        if pat.search(text):
            return pred, life_dom, pol, macro_hint

    # Fallback polarity
    pol = 0
    neg_hit = bool(_NEG_POLARITY_RE.search(text))
    pos_hit = bool(_POS_POLARITY_RE.search(text))
    if neg_hit and not pos_hit:
        pol = -1
    elif pos_hit and not neg_hit:
        pol = 1

    if _is_sport_category_value(llm_sport_category) or _is_sport_category_value(category) or primary_type == "sports_team":
        return "sports_general", "sports_perf", pol, "sports"
    if primary_type == "commodity":
        return "consumer_price_threshold", "consumer_price", pol, "economy_weather"
    return "general", "general", pol, None


def _classify_macro_domain(
    text: str,
    primary_type: Optional[str],
    predicate_family: str,
    entity_macro_hint: Optional[str],
    pred_macro_hint: Optional[str],
    category: str,
    llm_sport_category: str,
) -> str:
    """Assign exactly one of the 6 orthogonal macro domains."""
    if predicate_family in {"religion_or_absurd_tail", "math_conjecture_solved", "space_mission"}:
        return "science_weird_religion"
    if predicate_family in {"city_snow_or_temp", "consumer_price_threshold", "fed_rate_move", "company_bankruptcy_distress"}:
        return "economy_weather"
    if predicate_family in {"presidential_campaign_launch", "tax_or_bill_passed"}:
        return "politics_law"
    if predicate_family in {
        "album_release", "celebrity_engagement", "celebrity_pregnancy",
        "movie_or_game_delay", "super_bowl_halftime_performer",
        "time_person_of_year", "artist_auction_record", "box_office_milestone",
    }:
        return "entertainment_celebrity"
    if predicate_family in {"ai_model_leader", "ipo_listing"}:
        return "tech_ai"
    if predicate_family in {"championship_winner", "playoff_qualification", "sports_player_milestone", "athlete_retirement"}:
        return "sports"

    if pred_macro_hint:
        return pred_macro_hint
    if entity_macro_hint:
        return entity_macro_hint

    cat_l = f"{category or ''} {llm_sport_category or ''}".lower()
    if (
        _is_sport_category_value(llm_sport_category)
        or _is_sport_category_value(category)
        or primary_type in ("sports_team", "person_athlete")
        or "sport" in cat_l
    ):
        return "sports"
    if any(k in cat_l for k in ("politic", "elect", "law", "world", "geopolit", "gov")):
        return "politics_law"
    if any(k in cat_l for k in ("tech", "ai", "crypto", "science")):
        if re.search(r"\b(?:space|alien|jesus|math|conjecture|biology|physics|climate)\b", text, re.IGNORECASE):
            return "science_weird_religion"
        return "tech_ai"
    if any(k in cat_l for k in ("econ", "financ", "business", "weather", "macro", "commodit")):
        return "economy_weather"
    if any(k in cat_l for k in ("entertain", "culture", "pop", "music", "movie", "tv", "award", "celebrity")):
        return "entertainment_celebrity"

    if re.search(r"\b(?:ai|openai|anthropic|gpu|chip|software|app|robot|tesla|spacex|iphone)\b", text, re.IGNORECASE):
        return "tech_ai"
    if re.search(r"\b(?:senate|house|president|governor|mayor|trump|biden|harris|bill|tax|tariff|court|war|treaty)\b", text, re.IGNORECASE):
        return "politics_law"
    if re.search(r"\b(?:weather|snow|rain|temp|fed|gdp|cpi|inflation|recession|stock|bankrupt|oil|gold|gas)\b", text, re.IGNORECASE):
        return "economy_weather"
    if re.search(r"\b(?:album|movie|film|song|oscar|grammy|emmy|netflix|disney|game|celebrity|engaged|baby)\b", text, re.IGNORECASE):
        return "entertainment_celebrity"
    return "sports" if _SPORTS_CONTEXT_RE.search(text) else "politics_law"


def _compute_familiarity(
    text: str,
    entity_fam: float,
    primary_entity: Optional[str],
    primary_type: Optional[str],
    predicate_family: str,
    is_arbitrary_line: float,
    event_linked: int,
    volume_24h: Optional[float],
    market_id: Optional[int],
    raw_title: str,
    fun_mids: set[int],
    fun_titles: set[str],
) -> float:
    score = entity_fam

    # Boost major cultural/award/consumer predicates
    if predicate_family in {
        "super_bowl_halftime_performer", "time_person_of_year", "celebrity_engagement",
        "celebrity_pregnancy", "album_release", "movie_or_game_delay",
        "company_bankruptcy_distress", "presidential_campaign_launch",
        "religion_or_absurd_tail", "consumer_price_threshold", "championship_winner",
    }:
        score += 0.35
    elif predicate_family in {
        "award_win", "company_acquisition", "athlete_retirement",
        "ipo_listing", "box_office_milestone", "space_mission", "math_conjecture_solved",
        "artist_auction_record", "city_snow_or_temp",
    }:
        score += 0.25

    if primary_type == "commodity":
        score += 0.20

    # Curated fun_markets.json soft boost
    if (market_id is not None and market_id in fun_mids) or raw_title.strip().lower() in fun_titles:
        score += 0.40

    # Liquidity/event linkage soft signal (small so sleepers stay alive!)
    if event_linked:
        score += 0.15
    if volume_24h is not None and volume_24h >= 50000:
        score += 0.15

    # Penalties
    if is_arbitrary_line >= 3.0:
        score -= 0.70
    elif is_arbitrary_line >= 1.5:
        score -= 0.10

    if _PENALTY_OBSCURE_LEAGUE_RE.search(text):
        score -= 1.40
    if _PENALTY_TECHNICAL_RE.search(text):
        score -= 1.25
    if _PENALTY_DAILY_WEATHER_RE.search(text):
        score -= 0.90

    if primary_entity is None:
        score -= 0.55

    return round(max(0.0, min(4.0, score)), 3)


def _compute_stakes(text: str, predicate_family: str, atom_kind: str) -> float:
    low = text.lower()
    if any(k in low for k in ("jesus christ", "second coming", "earth flat", "world war iii", "world war 3", "nuclear weapon")):
        return 4.0
    if predicate_family == "religion_or_absurd_tail":
        return 3.8
    if predicate_family in {"company_bankruptcy_distress", "math_conjecture_solved"} or "recession" in low:
        return 3.5
    if predicate_family in {"presidential_campaign_launch", "super_bowl_halftime_performer", "time_person_of_year", "space_mission"}:
        return 3.1
    if predicate_family in {"championship_winner", "award_win", "company_acquisition", "ipo_listing", "tax_or_bill_passed", "fed_rate_move", "ai_model_leader"}:
        return 3.0
    if predicate_family in {"celebrity_engagement", "celebrity_pregnancy", "album_release", "movie_or_game_delay", "athlete_retirement", "ceo_or_coach_exit", "artist_auction_record", "box_office_milestone"}:
        return 2.6
    if predicate_family == "consumer_price_threshold":
        return 2.4
    if predicate_family == "playoff_qualification":
        return 2.0
    if predicate_family == "city_snow_or_temp":
        return 1.3 if "white christmas" in low or "christmas" in low else 0.9
    if predicate_family == "sports_player_milestone":
        return 1.2 if atom_kind == "binary_market" else 1.0
    return 1.6


def _heuristic_unaided_prior(predicate_family: str, macro_domain: str, text: str) -> float:
    low = text.lower()
    if predicate_family == "religion_or_absurd_tail":
        return 0.01
    if predicate_family == "math_conjecture_solved":
        return 0.04
    if predicate_family == "company_bankruptcy_distress":
        return 0.06
    if predicate_family == "artist_auction_record":
        return 0.12
    if predicate_family == "celebrity_engagement":
        return 0.18
    if predicate_family == "celebrity_pregnancy":
        return 0.16
    if predicate_family == "movie_or_game_delay":
        return 0.25
    if predicate_family == "album_release":
        return 0.32
    if predicate_family == "presidential_campaign_launch":
        return 0.20
    if predicate_family == "athlete_retirement":
        return 0.22
    if predicate_family == "super_bowl_halftime_performer":
        return 0.14
    if predicate_family == "time_person_of_year":
        return 0.14
    if predicate_family == "championship_winner":
        return 0.15
    if predicate_family == "award_win":
        return 0.18
    if predicate_family == "company_acquisition":
        return 0.12
    if predicate_family == "ipo_listing":
        return 0.28
    if predicate_family == "space_mission":
        return 0.15 if "mars" in low else 0.30
    if predicate_family == "consumer_price_threshold":
        return 0.32
    if predicate_family == "city_snow_or_temp":
        return 0.30
    if macro_domain == "sports":
        return 0.35
    return 0.40


_TRAIT_COLUMNS = (
    "vivid_scene_score",
    "turning_point_score",
    "opposing_reasons_score",
    "rooting_interest_score",
    "novelty_score",
    "curiosity_score",
    "conversation_score",
    "intuition_score",
    "specificity_score",
    "surprise_score",
)


def _is_llm_model_version(mv: Optional[str]) -> bool:
    if not mv:
        return False
    low = mv.lower()
    if low.startswith(("det_", "deterministic", "heuristic", "cached-gemini-decision-2")):
        return False
    return True


def _merge_cached_traits(
    existing_row: Optional[sqlite3.Row],
) -> tuple[dict[str, Optional[float]], Optional[str], Optional[float], Optional[float], Optional[float]]:
    """Extract cached 8-traits and any LLM-supplied familiarity/stakes/prior from an existing row."""
    traits: dict[str, Optional[float]] = {c: None for c in _TRAIT_COLUMNS}
    cached_json_str: Optional[str] = None
    fam_override: Optional[float] = None
    stakes_override: Optional[float] = None
    prior_override: Optional[float] = None

    if existing_row is None:
        return traits, cached_json_str, fam_override, stakes_override, prior_override

    cached_json_str = existing_row["cached_8_traits_json"]
    for c in _TRAIT_COLUMNS:
        v = existing_row[c]
        if v is not None:
            traits[c] = float(v)

    if cached_json_str:
        try:
            blob = json.loads(cached_json_str)
            if isinstance(blob, dict):
                # Map common cached trait keys without wiping existing values.
                key_map = {
                    "vivid_scene": "vivid_scene_score",
                    "vivid_scene_score": "vivid_scene_score",
                    "turning_point": "turning_point_score",
                    "turning_point_score": "turning_point_score",
                    "opposing_reasons": "opposing_reasons_score",
                    "opposing_reasons_score": "opposing_reasons_score",
                    "rooting_interest": "rooting_interest_score",
                    "rooting_interest_score": "rooting_interest_score",
                    "novelty": "novelty_score",
                    "novelty_score": "novelty_score",
                    "curiosity": "curiosity_score",
                    "curiosity_score": "curiosity_score",
                    "conversation": "conversation_score",
                    "conversation_score": "conversation_score",
                    "intuition": "intuition_score",
                    "intuition_score": "intuition_score",
                    "specificity": "specificity_score",
                    "specificity_score": "specificity_score",
                    "surprise": "surprise_score",
                    "surprise_score": "surprise_score",
                }
                for k, target in key_map.items():
                    if traits[target] is None and k in blob and blob[k] is not None:
                        try:
                            traits[target] = float(blob[k])
                        except (TypeError, ValueError):
                            pass
                if blob.get("familiarity_score") is not None:
                    fam_override = float(blob["familiarity_score"])
                elif blob.get("familiarity") is not None:
                    fam_override = float(blob["familiarity"])
                if blob.get("stakes_score") is not None:
                    stakes_override = float(blob["stakes_score"])
                elif blob.get("stakes") is not None:
                    stakes_override = float(blob["stakes"])
                if blob.get("unaided_prior_p") is not None:
                    prior_override = float(blob["unaided_prior_p"])
        except Exception:
            pass

    # If extra_json marks a prior as non-heuristic, preserve it too.
    extra_raw = existing_row["extra_json"]
    if extra_raw:
        try:
            extra = json.loads(extra_raw)
            if isinstance(extra, dict) and extra.get("prior_source") == "llm":
                if existing_row["unaided_prior_p"] is not None:
                    prior_override = float(existing_row["unaided_prior_p"])
        except Exception:
            pass

    return traits, cached_json_str, fam_override, stakes_override, prior_override


def _collect_target_atom_ids(conn: sqlite3.Connection) -> set[str]:
    """Return all book_valid=1 AND taste_valid=1 atom_ids plus all referenced in unified_judgments."""
    target_ids: set[str] = set()
    for row in conn.execute(
        "SELECT atom_id FROM market_atoms WHERE book_valid = 1 AND taste_valid = 1"
    ):
        target_ids.add(row[0])

    for row in conn.execute(
        "SELECT atom_ids_json, right_atom_ids_json FROM unified_judgments"
    ):
        for col in (row[0], row[1]):
            if not col:
                continue
            try:
                ids = json.loads(col)
                if isinstance(ids, list):
                    for aid in ids:
                        if isinstance(aid, str) and aid:
                            target_ids.add(aid)
            except Exception:
                pass
    return target_ids


def populate_atom_semantics(
    warehouse_db_path: Path,
    *,
    overwrite_deterministic_only: bool = True,
) -> dict[str, Any]:
    """Populate ``atom_semantics`` deterministically for all eligible & judged atoms.

    Parameters
    ----------
    warehouse_db_path:
        Path to the SQLite warehouse initialized via ``schema.init_warehouse``.
    overwrite_deterministic_only:
        When True (default), any row whose ``model_version`` is non-deterministic
        (e.g. LLM-populated) is left completely untouched.

    Returns
    -------
    dict with coverage counts, domain breakdowns, and predicate family histogram.
    """
    repo_root = Path(__file__).resolve().parents[2]
    fun_mids, fun_titles = _load_fun_markets(repo_root)

    conn = sqlite3.connect(str(warehouse_db_path))
    conn.row_factory = sqlite3.Row
    try:
        target_ids = _collect_target_atom_ids(conn)
        if not target_ids:
            return {
                "model_version": MODEL_VERSION,
                "target_atoms": 0,
                "written": 0,
                "skipped_llm": 0,
            }

        existing_map: dict[str, sqlite3.Row] = {}
        for row in conn.execute("SELECT * FROM atom_semantics"):
            existing_map[row["atom_id"]] = row

        # Fetch all market_atoms rows matching target_ids
        atoms: list[sqlite3.Row] = []
        id_list = sorted(target_ids)
        chunk = 900
        for i in range(0, len(id_list), chunk):
            sub = id_list[i : i + chunk]
            placeholders = ",".join("?" for _ in sub)
            atoms.extend(
                conn.execute(
                    f"""
                    SELECT atom_id, market_id, atom_kind, raw_title, canonical_proposition,
                           category, llm_sport_category, p_market, volume_24h, event_linked,
                           days_to_resolution
                    FROM market_atoms
                    WHERE atom_id IN ({placeholders})
                    """,
                    sub,
                ).fetchall()
            )

        written = 0
        skipped_llm = 0
        merged_cached_traits = 0
        with_entity = 0
        with_geo = 0
        with_num = 0
        macro_counts: Counter[str] = Counter()
        pred_counts: Counter[str] = Counter()

        upsert_rows: list[tuple[Any, ...]] = []
        for a in atoms:
            aid = a["atom_id"]
            existing = existing_map.get(aid)
            if (
                overwrite_deterministic_only
                and existing is not None
                and _is_llm_model_version(existing["model_version"])
            ):
                skipped_llm += 1
                continue

            raw_title = a["raw_title"] or ""
            canon_prop = a["canonical_proposition"] or raw_title
            text = f"{raw_title} {canon_prop}" if canon_prop != raw_title else raw_title
            category = a["category"] or ""
            llm_sport_cat = a["llm_sport_category"] or ""

            primary_entity, primary_type, secondary_entity, geo_anchor, geo_state, entity_fam, ent_macro = (
                _extract_entities_and_geo(text, category, llm_sport_cat)
            )
            predicate_family, life_domain, polarity, pred_macro = _extract_predicate(
                text, primary_type, category, llm_sport_cat
            )
            macro_domain = _classify_macro_domain(
                text, primary_type, predicate_family, ent_macro, pred_macro, category, llm_sport_cat
            )
            salient_num, salient_unit, is_arbitrary_line = extract_salient_number(raw_title)
            if salient_num is None and canon_prop != raw_title:
                salient_num, salient_unit, is_arbitrary_line = extract_salient_number(canon_prop)

            horizon_bucket = _horizon_bucket(a["days_to_resolution"])
            fam = _compute_familiarity(
                text=text,
                entity_fam=entity_fam,
                primary_entity=primary_entity,
                primary_type=primary_type,
                predicate_family=predicate_family,
                is_arbitrary_line=is_arbitrary_line,
                event_linked=int(a["event_linked"] or 0),
                volume_24h=a["volume_24h"],
                market_id=a["market_id"],
                raw_title=raw_title,
                fun_mids=fun_mids,
                fun_titles=fun_titles,
            )
            stakes = _compute_stakes(text, predicate_family, a["atom_kind"])
            prior_p = _heuristic_unaided_prior(predicate_family, macro_domain, text)

            traits, cached_json_str, _fam_ov, _stakes_ov, _prior_ov = _merge_cached_traits(existing)
            if cached_json_str:
                merged_cached_traits += 1
            # Keep familiarity_score, stakes_score, and unaided_prior_p on the uniform
            # deterministic [0, 4] / prior scale across ALL atoms to avoid missingness
            # and scale leakage from partial cached Gemini Decision 2 runs.
            prior_source = "heuristic"
            row_model_version = f"{MODEL_VERSION}+cached_g2" if cached_json_str else MODEL_VERSION

            # Keep any existing embedding_f32 intact
            embedding_f32 = existing["embedding_f32"] if existing is not None else None
            extra_obj: dict[str, Any] = {
                "prior_source": prior_source,
                "extractor": MODEL_VERSION,
                "fun_curated": (
                    (a["market_id"] is not None and int(a["market_id"]) in fun_mids)
                    or raw_title.strip().lower() in fun_titles
                ),
            }
            if existing is not None and existing["extra_json"]:
                try:
                    prev_extra = json.loads(existing["extra_json"])
                    if isinstance(prev_extra, dict):
                        prev_extra.update(extra_obj)
                        extra_obj = prev_extra
                except Exception:
                    pass

            if primary_entity:
                with_entity += 1
            if geo_anchor or geo_state:
                with_geo += 1
            if salient_num is not None:
                with_num += 1
            macro_counts[macro_domain] += 1
            pred_counts[predicate_family] += 1
            written += 1

            upsert_rows.append(
                (
                    aid,
                    row_model_version,
                    primary_entity,
                    primary_type,
                    secondary_entity,
                    geo_anchor,
                    geo_state,
                    macro_domain,
                    life_domain,
                    predicate_family,
                    int(polarity),
                    salient_num,
                    salient_unit,
                    horizon_bucket,
                    float(is_arbitrary_line),
                    float(fam),
                    float(stakes),
                    traits["vivid_scene_score"],
                    traits["turning_point_score"],
                    traits["opposing_reasons_score"],
                    traits["rooting_interest_score"],
                    traits["novelty_score"],
                    traits["curiosity_score"],
                    traits["conversation_score"],
                    traits["intuition_score"],
                    traits["specificity_score"],
                    traits["surprise_score"],
                    float(prior_p),
                    cached_json_str,
                    embedding_f32,
                    json.dumps(extra_obj, sort_keys=True, ensure_ascii=False),
                )
            )

        conn.executemany(
            """
            INSERT INTO atom_semantics (
                atom_id, model_version, primary_entity, primary_entity_type,
                secondary_entity, geo_anchor, geo_state, macro_domain,
                life_domain, predicate_family, polarity, salient_number,
                salient_unit, horizon_bucket, is_arbitrary_line,
                familiarity_score, stakes_score,
                vivid_scene_score, turning_point_score, opposing_reasons_score,
                rooting_interest_score, novelty_score, curiosity_score,
                conversation_score, intuition_score, specificity_score,
                surprise_score, unaided_prior_p, cached_8_traits_json,
                embedding_f32, extra_json
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            ON CONFLICT(atom_id) DO UPDATE SET
                model_version = excluded.model_version,
                primary_entity = excluded.primary_entity,
                primary_entity_type = excluded.primary_entity_type,
                secondary_entity = excluded.secondary_entity,
                geo_anchor = excluded.geo_anchor,
                geo_state = excluded.geo_state,
                macro_domain = excluded.macro_domain,
                life_domain = excluded.life_domain,
                predicate_family = excluded.predicate_family,
                polarity = excluded.polarity,
                salient_number = excluded.salient_number,
                salient_unit = excluded.salient_unit,
                horizon_bucket = excluded.horizon_bucket,
                is_arbitrary_line = excluded.is_arbitrary_line,
                familiarity_score = excluded.familiarity_score,
                stakes_score = excluded.stakes_score,
                vivid_scene_score = excluded.vivid_scene_score,
                turning_point_score = excluded.turning_point_score,
                opposing_reasons_score = excluded.opposing_reasons_score,
                rooting_interest_score = excluded.rooting_interest_score,
                novelty_score = excluded.novelty_score,
                curiosity_score = excluded.curiosity_score,
                conversation_score = excluded.conversation_score,
                intuition_score = excluded.intuition_score,
                specificity_score = excluded.specificity_score,
                surprise_score = excluded.surprise_score,
                unaided_prior_p = excluded.unaided_prior_p,
                cached_8_traits_json = excluded.cached_8_traits_json,
                embedding_f32 = excluded.embedding_f32,
                extra_json = excluded.extra_json
            """,
            upsert_rows,
        )
        conn.commit()

        denom = max(1, written)
        return {
            "model_version": MODEL_VERSION,
            "target_atoms": len(target_ids),
            "found_in_market_atoms": len(atoms),
            "written": written,
            "skipped_llm": skipped_llm,
            "merged_cached_traits": merged_cached_traits,
            "entity_coverage_pct": round(100.0 * with_entity / denom, 2),
            "geo_coverage_pct": round(100.0 * with_geo / denom, 2),
            "salient_number_coverage_pct": round(100.0 * with_num / denom, 2),
            "macro_domains": dict(macro_counts.most_common()),
            "predicate_families": dict(pred_counts.most_common()),
        }
    finally:
        conn.close()

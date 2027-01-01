"""The codes the four leagues' clubs go by, in full. Data only.

A code is read from this list and never guessed when it is on it: PHX is Phoenix, though
its letters also run through Philadelphia. Older and second forms are listed too.
"""

from __future__ import annotations

_NBA = """
ATL Atlanta Hawks|BOS Boston Celtics|BKN BRK Brooklyn Nets|CHA CHO Charlotte Hornets|CHI Chicago Bulls|
CLE Cleveland Cavaliers|DAL Dallas Mavericks|DEN Denver Nuggets|DET Detroit Pistons|GSW GS Golden State Warriors|
HOU Houston Rockets|IND Indiana Pacers|LAC Los Angeles Clippers|LAL Los Angeles Lakers|MEM Memphis Grizzlies|
MIA Miami Heat|MIL Milwaukee Bucks|MIN Minnesota Timberwolves|NOP NO New Orleans Pelicans|NYK NY New York Knicks|
OKC Oklahoma City Thunder|ORL Orlando Magic|PHI PHL Philadelphia 76ers|PHX PHO Phoenix Suns|
POR Portland Trail Blazers|SAC Sacramento Kings|SAS SA San Antonio Spurs|TOR Toronto Raptors|UTA UTAH Utah Jazz|
WAS WSH Washington Wizards
"""
_NFL = """
ARI ARZ AZ Arizona Cardinals|ATL Atlanta Falcons|BAL BLT Baltimore Ravens|BUF Buffalo Bills|CAR Carolina Panthers|
CHI Chicago Bears|CIN Cincinnati Bengals|CLE CLV Cleveland Browns|DAL Dallas Cowboys|DEN Denver Broncos|
DET Detroit Lions|GB GNB Green Bay Packers|HOU HST Houston Texans|IND Indianapolis Colts|
JAX JAC Jacksonville Jaguars|KC KAN Kansas City Chiefs|LV LVR Las Vegas Raiders|LAC Los Angeles Chargers|
LAR LA Los Angeles Rams|MIA Miami Dolphins|MIN Minnesota Vikings|NE NWE New England Patriots|
NO NOR New Orleans Saints|NYG New York Giants|NYJ New York Jets|PHI PHL Philadelphia Eagles|
PIT Pittsburgh Steelers|SF SFO San Francisco 49ers|SEA Seattle Seahawks|TB TAM Tampa Bay Buccaneers|
TEN Tennessee Titans|WAS WSH Washington Commanders
"""
_MLB = """
ARI AZ Arizona Diamondbacks|ATL Atlanta Braves|BAL Baltimore Orioles|BOS Boston Red Sox|CHC Chicago Cubs|
CWS CHW Chicago White Sox|CIN Cincinnati Reds|CLE Cleveland Guardians|COL Colorado Rockies|DET Detroit Tigers|
HOU Houston Astros|KC KCR Kansas City Royals|LAA ANA Los Angeles Angels|LAD Los Angeles Dodgers|MIA Miami Marlins|
MIL Milwaukee Brewers|MIN Minnesota Twins|NYM New York Mets|NYY New York Yankees|ATH OAK SAC Athletics|
PHI Philadelphia Phillies|PIT Pittsburgh Pirates|SD SDP San Diego Padres|SF SFG San Francisco Giants|
SEA Seattle Mariners|STL St. Louis Cardinals|TB TBR Tampa Bay Rays|TEX Texas Rangers|TOR Toronto Blue Jays|
WSH WAS WSN Washington Nationals
"""
_NHL = """
ANA Anaheim Ducks|BOS Boston Bruins|BUF Buffalo Sabres|CGY CAL Calgary Flames|CAR Carolina Hurricanes|
CHI Chicago Blackhawks|COL Colorado Avalanche|CBJ CLB Columbus Blue Jackets|DAL Dallas Stars|DET Detroit Red Wings|
EDM Edmonton Oilers|FLA Florida Panthers|LAK LA Los Angeles Kings|MIN Minnesota Wild|MTL MON Montreal Canadiens|
NSH NAS Nashville Predators|NJD NJ New Jersey Devils|NYI New York Islanders|NYR New York Rangers|OTT Ottawa Senators|
PHI Philadelphia Flyers|PIT Pittsburgh Penguins|SJS SJ San Jose Sharks|SEA Seattle Kraken|STL St. Louis Blues|
TBL TB Tampa Bay Lightning|TOR Toronto Maple Leafs|UTA UTAH Utah Mammoth|VAN Vancouver Canucks|
VGK VEG Vegas Golden Knights|WSH WAS Washington Capitals|WPG WIN Winnipeg Jets
"""


def _read(table: str) -> dict[str, str]:
    codes: dict[str, str] = {}
    for row in "".join(table.split("\n")).split("|"):
        words = row.split()
        cut = next(i for i, w in enumerate(words) if not w.isupper())
        for code in words[:cut]:
            if codes.setdefault(code, " ".join(words[cut:])) != " ".join(words[cut:]):
                raise ValueError(f"two clubs of one league share {code}")
    return codes


#: League alias to {code: the club's full name}.
CLUB_CODES = {"nba": _read(_NBA), "nfl": _read(_NFL), "mlb": _read(_MLB), "nhl": _read(_NHL)}


# Nicknames of two words. Every other club's is its last word.
_TWO_WORDS = ("Trail Blazers", "Red Sox", "White Sox", "Blue Jays", "Maple Leafs", "Red Wings", "Golden Knights", "Blue Jackets")
# Places a club has also been named for. The Athletics now go by the one word.
_ALSO_HOME = {
    "Athletics": ("Oakland", "Sacramento", "Las Vegas"), "Los Angeles Angels": ("Anaheim",), "Miami Marlins": ("Florida",),
    "Los Angeles Chargers": ("San Diego",), "Los Angeles Rams": ("St. Louis",), "Las Vegas Raiders": ("Oakland",),
    "Brooklyn Nets": ("New Jersey",),
}


def halves(club: str) -> tuple[str, str]:
    """A listed club's place and nickname."""
    cut = -2 if club.endswith(_TWO_WORDS) else -1
    return " ".join(club.split()[:cut]), " ".join(club.split()[cut:])


def homes(club: str) -> tuple[str, ...]:
    return (halves(club)[0], *_ALSO_HOME.get(club, ()))


def _places() -> dict[str, set[str]]:
    """The places each code can stand for: LA and CHI can be any club there, LAD and CHC only one.

    A code that ends on an initial of the nickname names the club.
    """
    places = {"DC": {"Washington"}}
    for table in CLUB_CODES.values():
        for code, club in table.items():
            place, nickname = halves(club)
            if place and code[-1] not in {w[0].upper() for w in nickname.split()}:
                places.setdefault(code, set()).add(place)
    return places


PLACE_CODES = _places()


def code_of(name: str) -> str:
    """The name as a code, or "" when it is not one on the list."""
    code = name.replace(".", "").strip()
    return code if code in PLACE_CODES or any(code in table for table in CLUB_CODES.values()) else ""

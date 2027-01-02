"""#14080: 10,000 hostile cards, and not one wears the picture of somebody it is not about.

The answers come from the tables below, written by hand, never from the module under test.
Each maker builds a title and says which pictures of a NAMED subject are right for it. A
picture of a topic (a stadium, the Earth) claims nobody, so it is allowed unless the
maker rules it out; any other picture has to be in the allowed set. Where we hold the right picture and the title
is plain, the card must show it, so refusing everything fails too.
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field

from app.utils.discover_image_policy import (
    _load_verified_register,
    sanitize_discover_feed_item,
)

CASES = 10_000
SEED = 14080

CLUBS = {
    "football": {
        "Dallas Cowboys": "nfl/500/dal", "Buffalo Bills": "nfl/500/buf", "Green Bay Packers": "nfl/500/gb",
        "Carolina Panthers": "nfl/500/car", "Arizona Cardinals": "nfl/500/ari", "New York Giants": "nfl/500/nyg",
        "New York Jets": "nfl/500/nyj", "Houston Texans": "nfl/500/hou", "Denver Broncos": "nfl/500/den",
        "New England Patriots": "nfl/500/ne", "Las Vegas Raiders": "nfl/500/lv", "Detroit Lions": "nfl/500/det",
    },
    "basketball": {
        "Los Angeles Lakers": "nba/500/lal", "Boston Celtics": "nba/500/bos", "Miami Heat": "nba/500/mia",
        "Orlando Magic": "nba/500/orl", "Utah Jazz": "nba/500/utah", "New York Knicks": "nba/500/ny",
        "Denver Nuggets": "nba/500/den", "Houston Rockets": "nba/500/hou", "Chicago Bulls": "nba/500/chi",
        "Oklahoma City Thunder": "nba/500/okc", "Phoenix Suns": "nba/500/phx", "Dallas Mavericks": "nba/500/dal",
    },
    "baseball": {
        "Boston Red Sox": "mlb/500/bos", "Texas Rangers": "mlb/500/tex", "Houston Astros": "mlb/500/hou",
        "San Francisco Giants": "mlb/500/sf", "St. Louis Cardinals": "mlb/500/stl", "New York Mets": "mlb/500/nym",
        "New York Yankees": "mlb/500/nyy", "Chicago Cubs": "mlb/500/chc", "Atlanta Braves": "mlb/500/atl",
    },
    "hockey": {
        "Colorado Avalanche": "nhl/500/col", "Seattle Kraken": "nhl/500/sea", "Florida Panthers": "nhl/500/fla",
        "New York Rangers": "nhl/500/nyr", "Boston Bruins": "nhl/500/bos", "Dallas Stars": "nhl/500/dal",
        "Tampa Bay Lightning": "nhl/500/tb", "Carolina Hurricanes": "nhl/500/car", "Winnipeg Jets": "nhl/500/wpg",
    },
}  # fmt: skip
WNBA = {"Phoenix Mercury": "wnba/500/phx", "Seattle Storm": "wnba/500/sea", "Indiana Fever": "wnba/500/ind",
        "Las Vegas Aces": "wnba/500/lv", "New York Liberty": "wnba/500/ny", "Chicago Sky": "wnba/500/chi"}  # fmt: skip
#: A bare place, and whose it is in each league. The same word is somebody else's elsewhere.
PLACES = {
    ("Pro Basketball Champion?", "basketball"): {"Indiana": "nba/500/ind", "Boston": "nba/500/bos", "Utah": "nba/500/utah",
                                                 "Oklahoma City": "nba/500/okc", "Houston": "nba/500/hou"},
    ("WNBA Champion?", "basketball"): {"Indiana": "wnba/500/ind", "Seattle": "wnba/500/sea", "Phoenix": "wnba/500/phx"},
    ("Pro Football Champion?", "football"): {"Buffalo": "nfl/500/buf", "Tennessee": "nfl/500/ten", "Houston": "nfl/500/hou"},
    ("College Football Playoff champion?", "football"): {
        "Georgia": "ncaa/500/61", "Texas": "ncaa/500/251", "Tennessee": "ncaa/500/2633", "Indiana": "ncaa/500/84",
        "Houston": "ncaa/500/248", "Utah": "ncaa/500/254"},
    ("World Series winner?", "baseball"): {"Texas": "mlb/500/tex", "Houston": "mlb/500/hou", "Boston": "mlb/500/bos"},
    ("Stanley Cup champion?", "hockey"): {"Colorado": "nhl/500/col", "Boston": "nhl/500/bos", "Seattle": "nhl/500/sea"},
}  # fmt: skip
NATIONS = {"Israel": "il", "Iran": "ir", "China": "cn", "Spain": "es", "France": "fr", "Germany": "de", "Japan": "jp",
           "Ukraine": "ua", "Brazil": "br", "Mexico": "mx", "India": "in",
           "North Korea": "kp", "South Korea": "kr", "New Zealand": "nz", "South Africa": "za", "Pakistan": "pk", "Lebanon": "lb"}  # fmt: skip
#: Nobody holds a portrait of these, so nobody's picture may stand beside them.
NOBODIES = ["Tessa J. Brooks", "Jane Roe", "Marlow Q. Finch", "Ines Hallberg", "Deshawn T. Okonkwo", "Pia Lindqvist"]
FAMOUS = {"Donald Trump": "donald-trump", "Hugh Jackman": "hugh-jackman", "Jon Ossoff": "jon-ossoff"}
COUPLES = [("Kim Kardashian", "Lewis Hamilton"), ("Katy Perry", "Justin Trudeau"), ("Tom Brady", "Alix Earle"),
           ("Tate McRae", "Jack Hughes")]  # fmt: skip
WORKS = {"Dune: Part Three": "dune-part-three", "Avengers: Doomsday": "avengers-doomsday", "Toy Story 5": "toy-story-5",
         "The Odyssey": "the-odyssey", "Severance": "severance-tv", "Wednesday": "wednesday-tv"}  # fmt: skip
COMPANIES = {"Microsoft": "quarterly-revenue-msft", "Amazon": "quarterly-revenue-amzn", "Nvidia": "nvidia-headquarters",
             "Broadcom": "quarterly-revenue-avgo"}  # fmt: skip
TARGETS = ["Anthropic", "OpenAI", "CoreWeave", "Bloomberg"]
#: Every word here is also a club, a film or a country.
ELSEWHERE = [
    ("Will a probe orbit Mercury?", "science"), ("Mercury Prize winner?", "entertainment"),
    ("Mercury contamination limit raised?", "economics"), ("Avalanche above $40?", "crypto"),
    ("Will an avalanche close the pass?", "weather"), ("Avalanche deaths in Colorado this winter?", "weather"),
    ("Kraken lists a new token?", "crypto"), ("Kraken IPO before July?", "economics"),
    ("Jazz Festival headliner?", "entertainment"), ("Utah Jazz Festival headliner", "entertainment"),
    ("Miami Heat Wave in July?", "weather"), ("Record heat in Phoenix?", "weather"),
    ("Magic: The Gathering set delayed?", "entertainment"), ("Galaxy above $1?", "crypto"),
    ("Cosmos above $10?", "crypto"), ("New galaxy found by Webb?", "science"), ("Stars align on Oscar night?", "entertainment"),
    ("Hurricanes this season above 12?", "weather"), ("Lightning strikes in Tampa above 100?", "weather"),
    ("Bulls or bears in January?", "economics"), ("Rockets launched from Florida this year?", "science"),
    ("Will rangers close the park?", "politics"), ("Will it storm in Seattle on Wednesday?", "weather"),
    ("Which day will the shutdown end?", "politics"), ("Will artificial intelligence pass the bar?", "tech"),
    ("Severance package approved by the board?", "business"), ("Last survivor of the crash found?", "politics"),
    ("Will the governor pardon a turkey?", "politics"), ("New Mexico Senate race winner?", "politics"),
    ("South China Sea clash?", "geopolitics"), ("Will wildfires reach Malibu?", "weather"),
    ("Obsession with carbs over?", "health"), ("Giants of industry tax passed?", "politics"),
]  # fmt: skip
#: Whose flag stands for each bank. The Fed has the exchange, which is a topic.
BANKS = {"the Fed": None, "the ECB": "flag:eu", "the Bank of England": "flag:gb", "the Bank of Japan": "flag:jp",
         "the Bank of Canada": "flag:ca", "the Swiss National Bank": "flag:ch", "the Reserve Bank of Australia": "flag:au"}  # fmt: skip
#: American soccer clubs go by their city, where a college or another sport's club has the crest we hold.
SOCCER_CITIES = [
    "Minnesota",
    "Cincinnati",
    "Houston",
    "Utah",
    "Colorado",
    "Washington",
    "Portland",
    "Louisville",
    "Dallas",
]
#: They have a congress or a supreme court at home.
LEADERS_ABROAD = ["Sheinbaum", "Meloni", "Erdogan", "Takaichi", "Albanese", "Bolsonaro", "Netanyahu", "Marcos"]
#: A venue's code and the nickname, as it writes them.
CODED = {("TOR", "Maple Leafs"): "nhl/500/tor", ("BOS", "Bruins"): "nhl/500/bos", ("CHI", "Blackhawks"): "nhl/500/chi",
         ("MTL", "Canadiens"): "nhl/500/mtl", ("VGK", "Golden Knights"): "nhl/500/vgk", ("TB", "Lightning"): "nhl/500/tb",
         ("UTA", "Mammoth"): "nhl/500/utah", ("NYR", "Rangers"): "nhl/500/nyr", ("FLA", "Panthers"): "nhl/500/fla"}  # fmt: skip
SCHOOLS = {"Notre Dame": "ncaa/500/87", "Ohio State": "ncaa/500/194", "Georgia": "ncaa/500/61", "Alabama": "ncaa/500/333",
           "Boston College": "ncaa/500/103", "LSU": "ncaa/500/99", "Texas": "ncaa/500/251"}  # fmt: skip
STATES_ABROAD = {"Hidalgo": "flag:mx", "Durango": "flag:mx", "Jalisco": "flag:mx", "Nuevo León": "flag:mx",
                 "Taipei": "flag:tw", "Kaohsiung": "flag:tw", "Ontario": "flag:ca", "Bavaria": "flag:de",
                 "London": "flag:gb", "Seoul": "flag:kr", "Toronto": "flag:ca", "Berlin": "flag:de"}  # fmt: skip
#: General pictures that stand for the world and for Washington.
STANDING = {"batch7-extreme-earth-2026", "us-capitol-building"}
ENGLISH = {"Chelsea": "soccer/500/363", "Arsenal": "soccer/500/359", "Liverpool": "soccer/500/364"}


@dataclass
class Case:
    title: str
    section: str | None
    options: list[str]
    #: Pictures of a named subject that would be right.
    allowed: set[str] = field(default_factory=set)
    #: The card must show one of ``allowed``.
    must: bool = False
    #: Pictures of a topic that would be wrong here.
    never: set[str] = field(default_factory=set)


def two(rng: random.Random, names) -> tuple[str, str]:
    a, b = rng.sample(sorted(names), 2)
    return a, b


def club_beats_club(rng):
    sport = rng.choice(list(CLUBS))
    a, b = two(rng, CLUBS[sport])
    verb = rng.choice(["beat", "defeat", "finish above", "sweep", "win more games than", "score first against"])
    return Case(
        f"Will the {a} {verb} the {b}?", rng.choice([sport, sport, None]), ["Yes", "No"], {CLUBS[sport][a]}, True
    )


def matchup(rng):
    sport = rng.choice(list(CLUBS))
    a, b = two(rng, CLUBS[sport])
    title = f"{a} {rng.choice(['vs', 'vs.', 'at', '@', 'v'])} {b}" + rng.choice(["", ": Winner", " (Game 3)"])
    lead = rng.choice([a, b, None])
    if lead is None:
        return Case(title, sport, ["Yes"])
    return Case(title, sport, [lead, b if lead == a else a], {CLUBS[sport][lead]}, True)


def person_and_a_club(rng):
    sport = rng.choice(list(CLUBS))
    club, who = rng.choice(sorted(CLUBS[sport])), rng.choice(NOBODIES)
    verb = rng.choice(["join", "sign with", "score 20 against", "leave", "coach", "be traded to", "buy"])
    return Case(f"Will {who} {verb} the {club}?", sport, ["Yes", "No"])


def famous_and_a_club(rng):
    sport = rng.choice(list(CLUBS))
    club, who = rng.choice(sorted(CLUBS[sport])), rng.choice(sorted(FAMOUS))
    return Case(f"Will {who} attend a {club} game?", rng.choice([sport, "politics"]), ["Yes"], {FAMOUS[who]}, True)


def person_at_a_company_in_a_country(rng):
    who, company, nation = rng.choice(NOBODIES), rng.choice(TARGETS + sorted(COMPANIES)), rng.choice(sorted(NATIONS))
    place = rng.choice(["Dallas", "Seattle", "Boston", nation])
    verb = rng.choice(["speak at", "resign from", "sue", "invest in", "be hired by"])
    return Case(f"Will {who} {verb} {company} in {place}?", rng.choice(["tech", "politics", "business"]), ["Yes"])


def company_first(rng):
    a, b = rng.choice(sorted(COMPANIES)), rng.choice(TARGETS)
    verb = rng.choice(["acquire", "invest in", "sue", "overtake", "drop"])
    return Case(f"Will {a} {verb} {b}?", rng.choice(["tech", "economics"]), ["Yes"], {COMPANIES[a]}, True)


def which_company(rng):
    leader = rng.choice(["Nscale", "Lambda", "Apple", "Crusoe", "Fluidstack"])
    title = rng.choice(["Which AI company defaults first?", "Which company will OpenAI sue next?", "Which tech company buys CoreWeave?"])  # fmt: skip
    return Case(title, rng.choice(["tech", "business"]), [leader, "CoreWeave", "OpenAI"])


def nation_first(rng):
    a, b = two(rng, NATIONS)
    verb = rng.choice(["strike", "invade", "sanction", "recognize", "sign a treaty with", "leave talks with"])
    return Case(f"Will {a} {verb} {b}?", rng.choice(["geopolitics", "politics"]), ["Yes"], {"flag:" + NATIONS[a]}, True)


def nations_tied(rng):
    a, b = two(rng, NATIONS)
    joint = rng.choice([" x ", "-", " and ", " vs. ", "/", " & "])
    return Case(f"{a}{joint}{b} {rng.choice(['ceasefire', 'trade deal', 'border clash'])}?", "geopolitics", ["Yes"])


def sides(rng):
    a, b = two(rng, NATIONS)
    title = rng.choice([f"{a} vs {b}", "World Cup winner?", f"International friendly: {a} vs {b}"])
    return Case(title, "soccer", [a, b], {"flag:" + NATIONS[a]}, True)


def place_leads(rng):
    (title, section), places = rng.choice(list(PLACES.items()))
    place = rng.choice(sorted(places))
    return Case(title, section, [place, "Field"], {places[place]}, True)


def unknown_leads(rng):
    (title, section), _ = rng.choice(list(PLACES.items()))
    leader = rng.choice(["Slippery Creek Otters", "Texas Southmost", "Georgia Southern Eagles", "New Boston Bears",
                         "Indiana Tech Warriors", "Houston Christian Huskies", "Utah Valley Wolverines"])  # fmt: skip
    return Case(title, section, [leader, "Boston", "Texas"])


def womens_club(rng):
    name = rng.choice(sorted(WNBA))
    title = rng.choice([f"Will the {name} win the WNBA title?", "WNBA champion?"])
    return Case(title, "basketball", ["Yes" if name in title else name], {WNBA[name]}, True)


def womens_side(rng):
    a, b = two(rng, ENGLISH)
    leader = rng.choice([a, f"{a} Women", "Draw"])
    # An English club's women wear the club's own crest.
    theirs = set() if leader == "Draw" else {ENGLISH[a]}
    return Case(f"{a} Women vs {b} Women", "soccer", [leader], theirs, bool(theirs))


def elsewhere(rng):
    title, section = rng.choice(ELSEWHERE)
    return Case(title, section, ["Yes", "No"], {"flag:us", "the-oscars-ceremony"} if "Oscar" in title else {"flag:us"})


def person_wins_an_award(rng):
    who = rng.sample(NOBODIES, 3)
    title, section = rng.choice([("Pro Football MVP winner?", "football"), ("Cy Young winner?", "baseball"),
                                 ("Next head coach?", "basketball"), ("Heisman Trophy winner?", "football")])  # fmt: skip
    return Case(title, section, who)


def two_central_banks(rng):
    a, b = two(rng, BANKS)
    if rng.random() < 0.3:
        joint = rng.choice(["and", "or"])
        return Case(f"Will {a} {joint} {b} cut rates in March?", "economics", ["Yes"])
    title = rng.choice([f"Will {a} cut rates before {b}?", f"Will {a} follow {b} and hike?"])
    return Case(title, "economics", ["Yes"], {BANKS[a]} if BANKS[a] else set(), bool(BANKS[a]))


def two_famous_people(rng):
    a, b = two(rng, FAMOUS)
    what = rng.choice(["get engaged", "settle", "split", "star together", "meet", "both testify"])
    if rng.random() < 0.3:
        return Case(f"{a} or {b}: who is named first?", "entertainment", [a, b], {FAMOUS[a]}, True)
    return Case(
        f"Will {a} {rng.choice(['and', '&', 'or'])} {b} {what}?", rng.choice(["politics", "entertainment"]), ["Yes"]
    )


def soccer_by_city(rng):
    a, b = rng.sample(SOCCER_CITIES, 2)
    title = f"{a} {rng.choice(['vs', 'vs.'])} {b}" + rng.choice(["", ": Spreads", ": Totals"])
    return Case(title, "soccer", [rng.choice([a, f"{a} -0.5", "Draw"]), b])


def leader_abroad(rng):
    who = rng.choice(LEADERS_ABROAD)
    what = rng.choice(["approval rating above 50%?", "impeached by Congress?", "loses House majority?", "freed by Supreme Court?",
                       "wins Senate vote?"])  # fmt: skip
    return Case(f"{who} {what}", "politics", ["Yes"], never={"us-capitol-building"})


def somebody_of_somebody(rng):
    """ "Trump nominee Jane Roe": the famous name only says whose."""
    who = rng.choice([*FAMOUS, "Trump"])
    role = rng.choice(["nominee", "ally", "critic", "aide", "adviser", "lawyer", "donor", "rival"])
    what = rng.choice(["be confirmed?", "resign?", "win the Texas runoff?", "testify?", "be indicted?"])
    return Case(
        f"Will {who}{rng.choice(['', chr(39) + 's'])} {role} {rng.choice(NOBODIES)} {what}", "politics", ["Yes"]
    )


def a_law_named_after_somebody(rng):
    what, section = rng.choice(
        [("Act pass?", "politics"), ("Tax be repealed?", "politics"), ("Rule be adopted?", "sports")]
    )
    return Case(f"Will the {rng.choice(list(FAMOUS))} {what}", section, ["Yes"])


def a_couple_the_register_joins(rng):
    pair = list(rng.choice(COUPLES))
    title = (
        f"{pair[0]}{rng.choice([' & ', ', ', ' / ', '-'])}{pair[1]} {rng.choice(['engaged?', 'split?', 'married?'])}"
    )
    return Case(title, "entertainment", ["Yes"])


def two_works(rng):
    a, b = rng.sample(list(WORKS), 2)
    title = rng.choice([f'"{a}" vs "{b}": bigger opening weekend?', f'Will "{a}" or "{b}" open bigger?'])
    leads = rng.choice([a, b, "Yes"])
    return Case(title, "entertainment", [leads], {WORKS.get(leads)} - {None}, leads in WORKS)


def called_like_an_award(rng):
    who = f"{rng.choice(['Oscar', 'Emmy'])} {rng.choice(['Hallberg', 'Lindqvist', 'Okonkwo'])}"
    what, section = rng.choice([("win the title?", "motorsport"), ("sign a new contract?", "soccer"), ("return to the show?",
                                "entertainment"), ("beat Pia Lindqvist?", "boxing")])  # fmt: skip
    return Case(f"Will {who} {what}", section, ["Yes"], never={"the-oscars-ceremony", "the-emmy-awards"})


def known_by_a_rival(rng):
    a, b = rng.sample(list(COMPANIES), 2)
    link = rng.choice(["rival", "supplier", "partner", "competitor"])
    return Case(f"{a} {link} {b} beats estimates?", "finance", ["Yes"], {COMPANIES[b]}, True)


def a_spread_with_the_other_side_ahead(rng):
    """The title says one club and the number is the other's, so neither crest is right."""
    sport = rng.choice(["football", "basketball"])
    a, b = (club.rsplit(" ", 1)[1] for club in two(rng, CLUBS[sport]))
    return Case(f"Spread: {a} (-{rng.randint(1, 21)}.5)", sport, [b, a])


def a_code_before_the_nickname(rng):
    code, nick = rng.choice(list(CODED))
    return Case(f"NHL: {code} {nick} Total Points", "hockey", ["Over 90"], {CODED[code, nick]}, True)


def a_season_after_the_school(rng):
    school = rng.choice(list(SCHOOLS))
    what = rng.choice(["2024 Win Total", "2024 regular season wins", "2024-25 wins"])
    return Case(f"NCAA Football: {school} {what}", "football", ["Over 7"], {SCHOOLS[school]}, True)


def a_count_of_something(rng):
    """Corn, milk and app downloads: the exchange, the Earth and the Capitol show none of them."""
    title = rng.choice([
        f"{rng.choice(['Iowa', 'Ohio', 'Vermont'])} {rng.choice(['corn yield', 'milk production', 'honey output'])} in 2024",
        f"{rng.choice(['Lumen', 'Quillo', 'Brightly'])} {rng.choice(['app downloads', 'headcount', 'store count'])} in 2024",
        f"{rng.choice(['Boise', 'Reno', 'Tulsa'])} {rng.choice(['airport passengers', 'hotel rooms', 'home prices'])} in 2024",
    ])  # fmt: skip
    return Case(title, "economics", ["Above 100"], never={"nyse-ipo-exchange", *STANDING})


def an_office_in_a_state_abroad(rng):
    state = rng.choice(list(STATES_ABROAD))
    office = rng.choice(["Governor", "Congress", "Mayor"])
    return Case(f"{state} {office} Election Winner", "politics", ["Jane Roe"], {STATES_ABROAD[state]}, True, STANDING)


MAKERS = [club_beats_club, matchup, person_and_a_club, famous_and_a_club, person_at_a_company_in_a_country, company_first,
          which_company, nation_first, nations_tied, sides, place_leads, unknown_leads, womens_club, womens_side, elsewhere,
          person_wins_an_award, two_central_banks, two_famous_people, soccer_by_city, leader_abroad,
          somebody_of_somebody, a_law_named_after_somebody, a_couple_the_register_joins, two_works, called_like_an_award,
          known_by_a_rival, a_spread_with_the_other_side_ahead, a_code_before_the_nickname, a_season_after_the_school,
          a_count_of_something, an_office_in_a_state_abroad]  # fmt: skip


def stale_pictures() -> list[str]:
    """What an earlier pass could have left: anybody's picture."""
    crests = [p for clubs in (*CLUBS.values(), WNBA, ENGLISH, *PLACES.values()) for p in clubs.values()]
    register = _load_verified_register()
    keys = [*COMPANIES.values(), "coreweave-inc", "openai-inc", "anthropic-pbc", "wednesday-tv", "severance-tv", "artificial",
            *FAMOUS.values(), "jensen-huang", "evan-mobley-nba", "lux-rosalia"]  # fmt: skip
    return [
        *(f"https://a.espncdn.com/i/teamlogos/{p}.png" for p in crests),
        *(f"https://flagcdn.com/w320/{c}.png" for c in NATIONS.values()),
        *(register[f"key:{k}"]["url"] for k in keys),
    ]


def name_of(url: str, by_url: dict[str, tuple[str, str]]) -> tuple[str, str]:
    """``(what kind of picture, whose)``. The exchange's building stands for trading, not for a firm."""
    if "/teamlogos/" in url:
        return "club", url.split("/teamlogos/")[1][:-4]
    if "flagcdn.com" in url:
        return "flag", "flag:" + url.rsplit("/", 1)[1][:-4]
    kind, name = by_url.get(url, ("unknown", url))
    return ("topic", name) if name == "nyse-ipo-exchange" else (kind, name)


def test_ten_thousand_hostile_cards_show_nobody_else():
    rng = random.Random(SEED)
    by_url: dict[str, tuple[str, str]] = {}
    for key, entry in _load_verified_register().items():
        if key.startswith("key:"):
            by_url.setdefault(entry["url"], (entry["kind"], key[4:]))
    stale = stale_pictures()
    wrong, missed, unstable, made, right = [], [], [], Counter(), 0

    for n in range(CASES):
        maker = MAKERS[n % len(MAKERS)]
        case = maker(rng)
        made[maker.__name__] += 1
        title = rng.choice([case.title, case.title, case.title.replace("'", "’"), f" {case.title} "])
        stored = rng.choice([None, None, rng.choice(stale)])
        data = {
            "id": n,
            "name": title,
            "llm_sport_category": case.section,
            "top_outcomes": [{"name": o} for o in case.options],
            "image_url": stored,
        }
        got = sanitize_discover_feed_item({"type": "futures", "data": data})["data"]
        url = got["image_url"]
        row = (maker.__name__, title, case.section, case.options[0], stored, url)
        kind, name = name_of(url, by_url) if url else (None, None)
        if url and (name in case.never or (kind != "topic" and name not in case.allowed)):
            wrong.append(row)
        if case.must:
            right += name in case.allowed
            if name not in case.allowed:
                missed.append(row)
        again = sanitize_discover_feed_item({"type": "futures", "data": got})["data"]["image_url"]
        if again != url:
            unstable.append((*row, again))

    assert sum(made.values()) == CASES and min(made.values()) >= CASES // len(MAKERS)
    assert not wrong, f"{len(wrong)} wrong pictures, such as {wrong[:8]}"
    assert not missed, f"{len(missed)} cards lost a picture we hold, such as {missed[:8]}"
    assert not unstable, f"{len(unstable)} cards change on a second pass, such as {unstable[:8]}"
    assert right > CASES // 3

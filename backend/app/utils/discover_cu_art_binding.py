"""Whose picture a card may wear: the club, country or company it is about, or nobody's.

A name in a title is not enough to put a picture beside it (#14080). "Georgia" is a
school, a U.S. state and a country; "Mercury" is a club, a planet and a prize; the
Buffalo Bills in "Will A throw 3 touchdowns vs. the Buffalo Bills?" are the opponent.
This module answers one thing, in three steps, without a clock, a table or a model:

1. ``read_contest``: which sport and which league the words of the title name.
2. Which clubs of THAT contest the name can mean. One club is an answer; two are none.
3. Whether the name is the card's subject: the leader, or the first name in the title.
   A name behind another name is an opponent, a venue or a guest, and two names joined
   by "vs", "and" or "x" are a tie.

``None`` means "nobody's picture", and the caller shows the contest's own picture
instead (227: A). A refusal costs one general picture; a guess costs a wrong one.

Pure and a leaf: it imports only the flag table.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import pairwise

from app.utils.nation_flags import nation_iso

# --- Words -----------------------------------------------------------------------

_TOKEN = re.compile(r"[^\W_]+(?:[.&'’][^\W_]+)*\.?")


@dataclass(frozen=True)
class _Word:
    text: str
    fold: str
    start: int
    end: int

    @property
    def capital(self) -> bool:
        return self.text[0].isupper()


def _bag(text: str) -> frozenset[str]:
    return frozenset(text.split())


def _fold(word: str) -> str:
    flat = unicodedata.normalize("NFKD", re.sub(r"['’]s$", "", word))
    return re.sub(r"[^a-z0-9]", "", flat.encode("ascii", "ignore").decode().lower())


@lru_cache(maxsize=4096)
def _words(text: str) -> tuple[_Word, ...]:
    found = (_Word(m[0], _fold(m[0]), m.start(), m.end()) for m in _TOKEN.finditer(text))
    return tuple(w for w in found if w.fold)


#: Capitalised words that name nobody: how a title asks, dates, and the contest itself.
_NOBODY = _bag("""
    a an the this that these those will would can could should shall may might do does did is are
    was were be been who whom whose which what when where why how many much high low times if any
    no yes not more most least less than at on in of for to from by with and or vs v x
    next new first last best top total number count amount exact final finals end start early late long
    before after during until through between within over under above below around about per
    january february march april june july august september october november december
    jan feb mar apr jun jul aug sep sept oct nov dec q1 q2 q3 q4
    monday tuesday wednesday thursday friday saturday sunday christmas thanksgiving
    day days week weekly month monthly year years season seasons game games series
    pro professional college national international world american league conference division
    championship championships champion champions title titles cup cups bowl super stanley trophy
    open masters tournament playoff playoffs semifinal semifinals quarterfinal quarterfinals round
    regular postseason preseason opener opening draft pick lottery award awards prize winner winners
    loser mvp rookie coach head manager gm owner team teams club clubs player players roster lineup
    win wins won winning beat beats defeat defeats lose loses make makes reach reaches advance
    advances finish finishes qualify qualifies clinch clinches sweep sweeps repeat relegated
    promoted get gets go goes have has host hosts score scores points goals runs touchdowns yards
    spread moneyline margin record seed seeds standings outcome result results matchup odds
    football basketball baseball hockey soccer men mens women womens fc cf
    nfl nba wnba mlb nhl mls ncaa ncaaf ncaab cfp cfb cbb fbs fcs afc nfc al nl nwsl wsl uefa fifa
    fiba euro euros east west north south eastern western northern southern central atlantic pacific
    premier champions europa liga serie bundesliga ligue copa carabao efl fa primera division group
    stage gold silver bronze medal olympic olympics winter summer
    president presidential presidency vice prime minister ministers chancellor king queen pope
    parliament parliamentary senate senator house congress governor gubernatorial mayor mayoral magistrate
    government cabinet election elections general primary runoff referendum vote votes party leader
    leaders leadership nominee candidate democratic republican democrats republicans supreme court
    federal state bank central reserve rate rates interest inflation cpi gdp growth recession
    unemployment tariff tariffs budget policy currency decision decisions effective
    war ceasefire peace deal treaty sanctions nuclear military troops strike strikes invasion
    border country countries nation nations regime assembly communist socialist labour conservative
    liberal knesset bundestag embassy secretary
    company companies stock stocks share shares price prices market cap earnings revenue quarter
    quarterly annual report ipo close closes closing hit hits inc corp corporation ltd plc llc co
    platforms platform holdings customers another former any deputy acting ministerprasident governing lord
    lead underwriter underwriters shareholder shareholders longest shortest highest lowest fewest streak streaks
    """)

_TIE = re.compile(r"\s*(?:vs?\.?|versus|and|or|x|at|@|&|\+|,|/|[-–—]+)\s*(?:the\s+)?", re.IGNORECASE)
_SPACE = re.compile(r"\s+(?:&\s+)?")


_NUMERAL = re.compile(r"[IVXL]+")


def _names_someone(word: _Word) -> bool:
    return (
        word.capital
        and word.fold not in _NOBODY
        and not word.fold.isdigit()
        and not _NUMERAL.fullmatch(word.text)  # "Super Bowl LXI"
    )


#: "Oscar Winner: Best Picture — A film": the award's own words name nobody.
_AWARD_DASH = re.compile(r"\bBest [A-Z][^:–—]{2,40} [-–—] ")


_TWO_WORKS = re.compile(r"[\"“]([^\"“”]+)[\"”]\s*(?:vs\.?|versus|or|and|,|&)\s*[\"“]([^\"“”]+)[\"”]")


def the_work_ahead(title: str | None, leader: str | None) -> str | None:
    """ "“A” or “B”: bigger opening?" is about the one that leads, and about neither without one."""
    ahead = _fold_all(leader or "")

    def one(match: re.Match[str]) -> str:
        return next((f'"{work}"' for work in match.groups() if _fold_all(work) == ahead), "two titles")

    return _TWO_WORKS.sub(one, title) if title else title


def a_side_by_its_surname(title: str | None, leader: str | None) -> str | None:
    """ "Ann Lee vs Jo Roe" with "Roe" ahead: the whole name of the side that leads."""
    head, _, tail = (title or "").partition(": ")  # "UFC 300: A vs B" and "A vs B: winner"
    bout = _PAIRING.split(head if _PAIRING.search(head) else tail)
    sides = [re.split(r"[,(]|\s[-–—]\s", side)[0].strip(" ?") for side in bout]
    ahead = _fold_all(leader or "")
    own = [side for side in sides if len(side.split()) in (2, 3) and _fold_all(side).rpartition(" ")[2] == ahead]
    return own[0] if ahead and len(sides) == 2 and len(own) == 1 else None


def joins_two_names(title: str | None, alias: str) -> bool:
    """The register files some couples under one of the two: "Ann Lee & Jo Roe"."""
    text = title or ""
    words = _words(text)
    want = tuple(w.fold for w in _words(alias))
    size = len(want)
    for i in range(len(words) - size + 1):
        if tuple(w.fold for w in words[i : i + size]) == want:
            gaps = range(i + 2, i + size - 1)
            return any(re.fullmatch(r"\s*[&,/+-]\s*", text[words[k - 1].end : words[k].start]) for k in gaps)
    return False


def _someone_before(text: str, words: tuple[_Word, ...], i: int) -> bool:
    """Another name comes first, so this one is an opponent, a venue or a guest.

    What follows a colon has a subject of its own: "Next film: Will A be cast?" A line of
    numbers does not: "A: 30+ points vs the Lakers" is about A.
    """
    clause = text.rfind(": ", 0, words[i].start)
    if award := _AWARD_DASH.search(text, clause + 1, words[i].start):
        clause = award.end() - 2
    if text[clause + 2 : clause + 3].isdigit():
        clause = -1
    return any(_names_someone(w) for w in words[:i] if w.start > clause)


def _part_of_a_longer_name(text: str, words: tuple[_Word, ...], i: int, j: int) -> bool:
    """``words[i:j]`` inside "Georgia Tech", "New Mexico" or "Independiente del Valle"."""
    if i and _SPACE.fullmatch(text[words[i - 1].end : words[i].start]):
        before = words[i - 1]
        if _names_someone(before) or before.text in _DIRECTIONS:
            return True
    if j < len(words) and _SPACE.fullmatch(text[words[j - 1].end : words[j].start]):
        after = words[j]
        if _names_someone(after) or after.fold in _NAME_LINKS or after.text == "State":
            return True
    return False


#: Words the contest list needs ("AFC East") that still open a longer name ("New Mexico").
_DIRECTIONS = _bag("New North South East West Northern Southern Eastern Western Central College")
_NAME_LINKS = _bag("de del do da di am sc ii iii b u17 u18 u19 u20 u21 u23 reserves")


# --- What a title is about, beneath how it says so -------------------------------

_CAP = r"(?!(?:Will|Would|Can|Could|Does|Do|Did|Is|Are|Was|Has|Have|Should|Who|When|How|What|Which)\b)[A-Z][\w.&-]*"
_NAMES = rf"(?:[Tt]he\s+)?{_CAP}(?:\s+{_CAP})*(?:['’]s?)?"
#: "a team other than the Thunder": whoever it is, it is not the Thunder.
_RULED_OUT = re.compile(
    r"\s+(?:other\s+than|except(?:\s+for)?|besides|excluding|instead\s+of|rather\s+than|apart\s+from|aside\s+from|"
    rf"not\s+named|without)\s+{_NAMES}(?:(?:,\s*(?:or\s+|and\s+)?|\s+(?:or|and|nor)\s+){_NAMES})*"
)
#: "Jane Roe's replacement" and "Jane Roe's wife" are not Jane Roe.
_SOMEBODY_ELSE = re.compile(
    rf"{_CAP}(?:\s+{_CAP}){{0,3}}['’]s?\s+((?:next\s+|new\s+|first\s+|ex-?\s*)?(?i:replacement|successor|predecessor|"
    r"wife|husband|spouse|son|daughter|brother|sister|mother|father|mom|dad|child|children|kids?|baby|girlfriend|"
    r"boyfriend|fianc[eé]e?|lawyers?|attorneys?|bridesmaids?|maid\s+of\s+honor|best\s+man|running\s+mate|"
    r"opponent|accusers?|campaign\s+manager|chief\s+of\s+staff|bodyguard|co-?stars?))\b"
)
#: "Nvidia rival AMD" is about AMD, and "Trump nominee Jane Roe" about Jane Roe.
_KNOWN_BY_ANOTHER = re.compile(
    rf"{_CAP}(?:\s+{_CAP}){{0,3}}(?:['’]s)?(?:\s+|-)(?:rivals?|competitors?|suppliers?|partners?|customers?|investors?|"
    r"backers?|backed|owned|funded|endorsed|nominees?|appointees?|ally|allies|critics?|lawyers?|attorneys?|advis[eo]rs?|"
    r"aides?|envoys?|donors?|shooters?|friends?|foes?|loyalists?|opponents?|challengers?|ex|"
    r"(?:son|daughter|brother|sister|father|mother)-in-law|"
    # "Will Trump pick Jane Roe?" is Trump's choice.
    rf"picks?(?=\s+{_CAP}(?:\s+{_CAP}){{1,2}}\s+(?:be|win|wins|get|become|lose|withdraw|testify|resign|confirmed)\b))"
    r"\s+(?=[A-Z])"
)
_AMERICAN_ACT = re.compile(
    r"\bAmerican(?=\s+(?:air\s?)?(?:strikes?|troops|forces|military|invasion|attack|sanctions|soldiers)\b)"
)
#: What a person is, between a club or a country and the person's own name.
_JOBS = _bag("""quarterback qb receiver back guard center forward pitcher catcher striker goalkeeper goalie
    midfielder defender winger linebacker cornerback safety tackle end outfielder shortstop infielder star rookie
    coach manager owner gm captain legend great ceo cfo founder cofounder chair chairman chairwoman boss director
    president minister governor mayor senator representative congressman congresswoman secretary chancellor king queen
    prince princess""")
_BEFORE_A_JOB = _bag(
    "wide tight running starting backup veteran interim assistant head prime vice deputy general former"
)


#: Will "Canada" be said on a show: the word is an answer, and the card is about the show.
_A_WORD_TO_SAY = re.compile(
    r"[\"“][^\"“”]+[\"”](?=\s+(?:be\s+)?(?:said|mentioned)\b)|(?<=\bsay\s)[\"“][^\"“”]+[\"”]|(?<=\bmention\s)[\"“][^\"“”]+[\"”]"
)


def asked_about(title: str | None) -> str:
    """The title without the names that only say where somebody works, or who it is not.

    "Will Bills quarterback Jane Roe win?" is about Jane Roe, "a team other than the
    Bills" is about the rest, and "Jane Roe's replacement" is about somebody else.
    """
    text = _A_WORD_TO_SAY.sub("a word", title or "")
    text = _KNOWN_BY_ANOTHER.sub("", _RULED_OUT.sub("", text))
    text = _SOMEBODY_ELSE.sub(r"the \1", text)
    text = _AMERICAN_ACT.sub("U.S.", text)
    words = _words(text)
    for i in range(2, len(words) - 1):
        if not (_names_someone(words[i]) and _names_someone(words[i + 1])):
            continue
        if not _SPACE.fullmatch(text[words[i].end : words[i + 1].start]):
            continue
        j = i
        while j and words[j - 1].fold in _JOBS | _BEFORE_A_JOB and text[words[j - 1].end : words[j].start].isspace():
            j -= 1
        k, owned = j, text[words[j - 1].end : words[j].start].strip() in {"'", "’"} or words[j - 1].text[-2:] in {
            "'s",
            "’s",
        }
        if j == i and not owned:
            continue
        while k and (_names_someone(words[k - 1]) or words[k - 1].text in _DIRECTIONS):
            k -= 1
        if k < j and (j < i or owned):
            while k and words[k - 1].fold in {"the", "ex", "former"}:
                k -= 1
            return text[: words[k].start] + text[words[i].start :]
    return text


# --- The contest -----------------------------------------------------------------


@dataclass(frozen=True)
class Contest:
    """What the title and its section say is being played."""

    sport: str | None = None
    league: str | None = None
    women: bool = False
    #: The section is a subject of its own (weather, crypto) and the title names no sport.
    elsewhere: bool = False
    #: Another country's soccer, where "Inter" and "Barcelona" are other clubs.
    abroad: bool = False
    uruguay: bool = False
    #: Only "sports" and "playoffs" say what this is, so a nickname is a team's and no plain word.
    some_playoffs: bool = False


#: Read in order; the first that matches names the league. "other" is a league whose clubs
#: we hold no pictures of, and whose cities and nicknames belong to clubs we do.
_LEAGUES: tuple[tuple[str, str | None, str], ...] = (
    (
        "other",
        "hockey",
        r"pwhl|walter\s+cup|ahl|calder\s+cup|echl|khl|shl|ohl|whl|qmjhl|memorial\s+cup|spengler\s+cup|swiss\s+national",
    ),
    ("other", "rugby", r"nrl|super\s+rugby|urc|united\s+rugby|state\s+of\s+origin|dally\s+m"),
    ("other", "football", r"ufl|usfl|xfl|cfl|grey\s+cup"),
    ("other", "australian football", r"afl(?!-cio)|aflw"),
    (
        "other",
        "baseball",
        r"kbo|npb|cpbl|korean\s+series|japan\s+series|(?:central|pacific|little|minor|mexican)\s+league|triple-a",
    ),
    ("other", "basketball", r"g[-\s]league|big3|euroleague|eurocup|nbl|acb|unrivaled|lega\s+basket|summer\s+league"),
    (
        "other",
        "cricket",
        r"(?:indian|caribbean|bangladesh|lanka|delhi|women['’]?s)\s+premier\s+league|big\s+bash|ipl|wpl|sa20",
    ),
    ("wnba", "basketball", r"wnba|commissioner['’]?s\s+cup|(?:women'?s\s+pro|pro\s+women'?s)\s+basketball"),
    (
        "ncaa",
        None,
        (
            r"college|w?ncaa\w*|cfp|cfb|cbb|ap\s+(?:poll|top\s*25)|coaches\s+poll|march\s+madness|final\s+four|heisman|fbs|fcs|big\s+(?:ten|12|east|sky|west)|"
            r"pac-?12|sun\s+belt|mountain\s+west|conference\s+usa|american\s+(?:athletic\s+)?conference|ivy\s+league|"
            r"horizon\s+league|summit\s+league|missouri\s+valley|patriot\s+league|atlantic\s+(?:10|sun|coast)|"
            r"frozen\s+four|sweet\s+(?:16|sixteen)|elite\s+(?:8|eight)|arch\s+madness|(?<!high )schools?|university|"
            r"(?:orange|rose|sugar|cotton|fiesta|peach|iron|egg)\s+bowl|super\s+regionals?|national\s+championship|"
            r"maui\s+invitational|players\s+era"
        ),
    ),
    (
        "nation",
        None,
        (
            r"(?<!club )world\s+cup|euro\s+(?:19|20)\d\d|euros|nations\s+league|copa\s+am[eé]rica|afcon|africa\s+cup|"
            r"asian\s+cup|gold\s+cup|olympics?|fiba|eurobasket|world\s+baseball\s+classic|six\s+nations|"
            r"rugby\s+championship|iihf|world\s+juniors?|international\s+friendly|national\s+team|"
            r"(?:hockey\s+world|world\s+(?:ice\s+)?hockey)\s+championships?|(?:4|four)\s+nations|wbc|premier\s?12|"
            r"caribbean\s+series|americup|la\s?28"
        ),
    ),
    (
        "nfl",
        "football",
        r"nfl|pro\s+football|super\s+bowl|afc(?!\s+(?:bournemouth|wimbledon|ajax|champions|challenge|asian|cup)\b)|nfc",
    ),
    ("nba", "basketball", r"nba|pro\s+basketball"),
    ("nhl", "hockey", r"nhl|pro\s+hockey|stanley\s+cup"),
    ("mlb", "baseball", r"mlb|pro\s+baseball|world\s+series|cy\s+young|(?:american|national)\s+league"),
    (
        "soccer",
        "soccer",
        (
            r"premier\s+league|epl|champions\s+league|europa\s+league|conference\s+league|la\s+liga|serie\s+a|bundesliga|"
            r"ligue\s+1|mls|fa\s+cup|carabao\s+cup|efl|copa\s+(?:del\s+rey|libertadores|sudamericana)|"
            r"liga\s+profesional|club\s+world\s+cup|nwsl|wsl|uefa|fifa|ballon\s+d['’]or|football\s+association|"
            r"(?:english|african|european|world)\s+football|football\s+club|afc\s+(?:bournemouth|wimbledon|ajax|champions|challenge)|"
            r"brasileir\w+|ligapro|liga\s+mx|a-league"
        ),
    ),
)
_LEAGUE_RES = tuple(
    (league, sport, re.compile(rf"\b(?:{words})\b", re.IGNORECASE)) for league, sport, words in _LEAGUES
)
#: Conferences whose letters mean something else outside sport ("the SEC approves").
_COLLEGE_LETTERS = re.compile(r"\b(?:SEC|ACC|AAC|CAA|MAC|WCC|MVC|MEAC|SWAC|SoCon|CUSA|CWS|NIT|Southland)\b")
#: Phrases that several sports use. The section decides which sport it is.
_SHARED_PHRASE = re.compile(
    r"\b(?:premier|champions|national|american|conference)\s+league\b|\bserie\s+a\b|\bafc\b|\bworld\s+series\b",
    re.IGNORECASE,
)
#: Colleges have no divisions, and their conferences have names.
_PRO_TABLE = re.compile(
    r"\b(?:(?:eastern|western)\s+conference|(?:atlantic|central|southeast|northwest|southwest|pacific|metropolitan)\s+division)\b",
    re.IGNORECASE,
)
_COLLEGE_SPORT = {
    "football": re.compile(r"\b(?:heisman|cfp|cfb|fbs|fcs)\b", re.IGNORECASE),
    "basketball": re.compile(r"\b(?:march\s+madness|cbb|sweet\s+(?:16|sixteen)|final\s+four)\b", re.IGNORECASE),
}
_ANOTHER_GAME = re.compile(
    r"\b(?:darts|poker|snooker|handball|volleyball|chess|bowling(?!\s+green)|kabaddi|"
    # "Falcons" and "Kings" play these too.
    r"esports|counter-?\s?strike|cs:?\s?go|cs2|rocket\s+league|rlcs|valorant|vct|dota|league\s+of\s+legends|lol|iem|"
    r"overwatch|call\s+of\s+duty|bo[135])\b",
    re.IGNORECASE,
)
#: A school is the same school at volleyball.
_A_COLLEGE_GAME = re.compile(r"\bncaa\b|\bcollege\s+volleyball\b", re.IGNORECASE)
_SOCCER_ABROAD = re.compile(
    r"\b(?:brasileir\w+|libertadores|sudamericana|copa\s+do\s+brasil|a-?league|liga\s?mx|ligapro|[jk]\d?[-\s]?league\d?|usl|caf|"
    r"conmebol|campeonato|ga[uú]ch\w+|"
    r"(?:ecuador|urugua|argentin|chile|colombia|peru|mexic|paragua|bolivia|venezuel|brazil|saudi|egypt|australia|"
    r"japan|korea|chinese|indian|south\s+africa)\w*\s+(?:\w+\s+){0,3}(?:league|liga|primera|serie|cup|championship)|"
    # And by who is on the other side.
    r"emelec|ldu|liga\s+de\s+quito|guayaquil|sydney|melbourne|perth\s+glory|brisbane|adelaide|wellington|macarthur|"
    r"central\s+coast|auckland|jets|flamengo|palmeiras|cruzeiro|corinthians|s[aã]o\s+paulo|santos|gr[eê]mio|botafogo|"
    r"fluminense|vasco|bahia|fortaleza|cear[aá]|juventude|sport\s+recife|bragantino|mirassol|goi[aá]s|caxias|ypiranga|"
    r"vit[oó]ria(?!\s+(?:sc|(?:de\s+)?(?:guimar|set[uú]bal)))|"
    r"cuiab[aá]|"
    r"athletico|am[eé]rica|chapecoense|coritiba|remo|boca\s+juniors|river\s+plate|(?<!real )racing\s+club(?!\s+de\s+(?:lens|strasbourg|santander|ferrol))|independiente|san\s+lorenzo|"
    r"estudiantes|talleres|v[eé]lez|rosario|newell['’]?s|lan[uú]s|hurac[aá]n|argentinos|banfield|tigre|platense|gimnasia|"
    r"instituto|sarmiento|aldosivi|nacional|universidad|universitario|colo[-\s]colo|cat[oó]lica|aucas|delf[ií]n|"
    r"cuenca|olimpia|cerro|libertad|guaran[ií]|alianza|sporting\s+cristal|cienciano|melgar|bol[ií]var|the\s+strongest|"
    r"junior\s+(?:de\s+)?barranquilla|junior\s+fc|millonarios|tolima|santa\s+fe|once\s+caldas|caracas|t[aá]chira|chivas|cruz\s+azul|pumas|tigres|monterrey|"
    r"toluca|pachuca|necaxa|quer[eé]taro|puebla|tijuana|san\s+luis)\b|"
    r"\((?:URU|ECU|BRA|ARG|CHI|COL|PER|PAR|BOL|VEN|MEX|AUS)\)",
    re.IGNORECASE,
)
_URUGUAYAN = re.compile(
    r"\burugua|\(uru\)|\bpe[nñ]arol|\bdefensor|\bdanubio|\bmontevideo|\bboston\s+river|\bmiramar|\bprogreso|"
    r"\bcerro\s+largo",
    re.IGNORECASE,
)
#: Uruguay's Liverpool and Wanderers say where a River Plate plays, and not where a Liverpool does.
_ALSO_IN_URUGUAY = re.compile(r"\bliverpool|(?<!santiago )\bwanderers", re.IGNORECASE)
#: What the American conference has. "Hull City AFC" and "AFC Telford" are the clubs of a town.
_A_CONFERENCE_HAS = (
    r"(?!\s*(?:&|/|-|and|or|vs\.?)\s*NFC\b|\s+(?i:champions?|championship|north|south|east|west|divisional|division|wild|"
    r"teams?|title|conference|pro|player|offensive|defensive|coach|rookie|mvp|race|finals?|playoffs?|seeds?|top|bye|home|"
    r"standings|brackets?|winners?|no\.)\b|\s+[#\d])"
)
_A_CLUB_CALLED_AFC = re.compile(
    rf"\b(?!(?:The|An|NFL|NFC|Will|Win|Which|Pro|Football)\b)[A-Z][\w'’.&-]*\s+AFC\b{_A_CONFERENCE_HAS}|"
    rf"(?:^|:\s+|\bvs?\.?\s+)AFC\b{_A_CONFERENCE_HAS}\s+['’]?[A-Z\d]"
)
#: "England: National League North" is soccer's. "Rookie of the Year: National League" is baseball's.
_NATIONAL_LEAGUE_OF = re.compile(r"^([A-Z][\w -]*):\s+National\s+League\b")
_SPORT_WORD = re.compile(r"\b(football|basketball|baseball|hockey|soccer|rugby|cricket)\b", re.IGNORECASE)
_WOMEN = re.compile(r"\b(?:wom[ae]n(?:['’]?s)?|ladies|lady|girls|nwsl|wsl|wnba|pwhl)\b", re.IGNORECASE)
_SECTION_SPORT = {
    "football": "football", "nfl": "football", "ncaaf": "football",
    "basketball": "basketball", "nba": "basketball", "wnba": "basketball", "ncaab": "basketball",
    "baseball": "baseball", "mlb": "baseball", "hockey": "hockey", "nhl": "hockey",
    "soccer": "soccer", "rugby": "rugby", "cricket": "cricket",
}  # fmt: skip
_SECTION_LEAGUE = {"nfl", "nba", "wnba", "mlb", "nhl"}
_OPEN_SECTIONS = {"", "sports", "unknown", "other", "general"}


@lru_cache(maxsize=4096)
def read_contest(title: str | None, section: str | None = None) -> Contest:
    """The title's own words outrank the section: "College Baseball" filed under basketball."""
    text, cat = title or "", (section or "").strip().lower()
    women = bool(_WOMEN.search(text)) or cat == "wnba"
    league, sport = None, None
    of_section = _SECTION_SPORT.get(cat)
    spoken = {m.lower() for m in _SPORT_WORD.findall(text)}
    if not of_section and (
        _A_CLUB_CALLED_AFC.search(text)
        or (
            (abroad := _NATIONAL_LEAGUE_OF.match(text))
            and (nation_iso(abroad[1]) or _fold(abroad[1]) in _MORE_COUNTRIES)
        )
        # "Dijon Football Côte d'Or vs. Stade Lavallois FC"
        or (spoken == {"football"} and re.search(r"\bFC\b", text))
    ):
        of_section = "soccer"
    if of_section == "soccer":
        spoken.discard("football")
    if _ANOTHER_GAME.search(text) and not of_section and not _A_COLLEGE_GAME.search(text):
        return Contest(elsewhere=True)
    for name, its_sport, pattern in _LEAGUE_RES:
        if not (found := pattern.search(text)):
            continue
        other = of_section if of_section else next(iter(spoken)) if len(spoken) == 1 else None
        # American football has no league of these names, and some venues file soccer under "football".
        soccer_only = other == "football" and its_sport == "soccer"
        if its_sport and other and other != its_sport and not soccer_only and _SHARED_PHRASE.fullmatch(found[0]):
            continue
        league, sport = name, its_sport
        break
    if league not in {"other", "ncaa"} and (of_section or spoken or cat == "sports") and _COLLEGE_LETTERS.search(text):
        league, sport = "ncaa", None
    if sport is None and len(spoken) == 1:
        sport = next(iter(spoken))
    if league is None:
        if cat in _SECTION_LEAGUE:
            league = cat
        elif cat in {"ncaaf", "ncaab"} or (cat == "sports" and sport is None and "Notre Dame" in text):
            league = "ncaa"  # a cathedral anywhere else
    sport = sport or of_section
    if sport is None and league == "ncaa":
        sport = next((name for name, words in _COLLEGE_SPORT.items() if words.search(text)), None)
    if league is None and sport in {"basketball", "hockey"} and _PRO_TABLE.search(text):
        league = "nba" if sport == "basketball" else "nhl"
    if women and league == "nba":
        league = "wnba"
    return Contest(
        sport,
        league,
        women,
        elsewhere=sport is None and cat not in _OPEN_SECTIONS,
        abroad=sport == "soccer" and bool(_SOCCER_ABROAD.search(text) or _URUGUAYAN.search(text)),
        uruguay=sport == "soccer" and bool(_URUGUAYAN.search(text) or _ALSO_IN_URUGUAY.search(text)),
        some_playoffs=sport is None and cat == "sports" and bool(re.search(r"\bplay-?offs?\b", text, re.IGNORECASE)),
    )


# --- Clubs -----------------------------------------------------------------------

_LEAGUE_SPORT = {
    "nfl": "football", "nba": "basketball", "wnba": "basketball",
    "mlb": "baseball", "nhl": "hockey", "soccer": "soccer",
}  # fmt: skip
_TWO_WORD_NICKNAMES = (
    "red sox", "white sox", "blue jays", "trail blazers", "golden knights", "maple leafs",
    "blue jackets", "red wings", "hockey club",
)  # fmt: skip
_SHORT_PLACES = {
    "los angeles": ("la",), "new york": ("ny",), "san francisco": ("sf",), "tampa bay": ("tb", "tampa"),
    "kansas city": ("kc",), "green bay": ("gb",), "oklahoma city": ("okc",), "las vegas": ("lv", "vegas"),
    "new jersey": ("nj",), "st louis": ("stl",),
}  # fmt: skip

#: Codes a venue or a league writes another way: "UTA Mammoth", "LAK Kings".
_OTHER_CODES = {
    "utah": "uta",
    "la": "lak",
    "nj": "njd",
    "sj": "sjs",
    "tb": "tbl",
    "wsh": "was",
    "ny": "nyk",
    "gs": "gsw",
}

#: More clubs by their picture's path, each looked at by eye before it was listed.
#: "School|Mascot|other names"; the school stands alone only in a college contest.
_SCHOOLS = {
    189: "Bowling Green|Falcons", 2006: "Akron|Zips", 2050: "Ball State|Cardinals", 2117: "Central Michigan|Chippewas",
    2198: "Eastern Kentucky|Colonels", 2199: "Eastern Michigan|Eagles", 2309: "Kent State|Golden Flashes",
    2459: "Northern Illinois|Huskies|NIU",
    254: "Utah|Utes", 130: "Michigan|Wolverines", 99: "LSU|Tigers", 145: "Ole Miss|Rebels|Mississippi",
    245: "Texas A&M|Aggies", 2641: "Texas Tech|Red Raiders", 201: "Oklahoma|Sooners",
    2390: "Miami|Hurricanes|Miami FL|Miami Florida", 30: "USC|Trojans|Southern California",
    252: "BYU|Cougars|Brigham Young", 26: "UCLA|Bruins", 2294: "Iowa|Hawkeyes",
    41: "UConn|Huskies|Connecticut", 2579: "South Carolina|Gamecocks", 150: "Duke|Blue Devils",
    96: "Kentucky|Wildcats", 2305: "Kansas|Jayhawks", 153: "North Carolina|Tar Heels|UNC",
    12: "Arizona|Wildcats", 248: "Houston|Cougars", 57: "Florida|Gators", 2: "Auburn|Tigers",
    8: "Arkansas|Razorbacks", 127: "Michigan State|Spartans|Michigan St.", 356: "Illinois|Fighting Illini",
    2509: "Purdue|Boilermakers", 2250: "Gonzaga|Bulldogs", 66: "Iowa State|Cyclones|Iowa St.",
    258: "Virginia|Cavaliers", 97: "Louisville|Cardinals", 238: "Vanderbilt|Commodores",
    142: "Missouri|Tigers|Mizzou", 264: "Washington|Huskies", 158: "Nebraska|Cornhuskers",
    275: "Wisconsin|Badgers", 2628: "TCU|Horned Frogs", 239: "Baylor|Bears",
    9: "Arizona State|Sun Devils|Arizona St.", 2306: "Kansas State|Wildcats|Kansas St.",
    38: "Colorado|Buffaloes", 52: "Florida State|Seminoles|Florida St.", 183: "Syracuse|Orange",
    152: "NC State|Wolfpack|North Carolina State", 259: "Virginia Tech|Hokies", 221: "Pittsburgh|Panthers|Pitt",
    277: "West Virginia|Mountaineers", 2132: "Cincinnati|Bearcats", 2655: "Tulane|Green Wave",
    256: "James Madison|Dukes", 349: "Army|Black Knights", 2426: "Navy|Midshipmen", 235: "Memphis|Tigers",
    77: "Northwestern|Wildcats", 2599: "St. John's|Red Storm", 222: "Villanova|Wildcats",
    156: "Creighton|Bluejays", 269: "Marquette|Golden Eagles", 120: "Maryland|Terrapins",
    164: "Rutgers|Scarlet Knights", 135: "Minnesota|Golden Gophers",
    197: "Oklahoma State|Cowboys|Oklahoma St.", 204: "Oregon State|Beavers|Oregon St.",
    265: "Washington State|Cougars|Washington St.", 59: "Georgia Tech|Yellow Jackets",
    344: "Mississippi State|Bulldogs|Mississippi St.", 103: "Boston College|Eagles",
    # Already pictured; these add the names they go by.
    84: "Indiana|Hoosiers", 194: "Ohio State|Buckeyes|Ohio St.", 2483: "Oregon|Ducks", 251: "Texas|Longhorns",
    61: "Georgia|Bulldogs", 213: "Penn State|Nittany Lions|Penn St.", 87: "Notre Dame|Fighting Irish",
    333: "Alabama|Crimson Tide", 2633: "Tennessee|Volunteers|Vols|Lady Vols", 228: "Clemson|Tigers",
    68: "Boise State|Broncos|Boise St.", 2567: "SMU|Mustangs", 193: "Miami|RedHawks|Miami OH|Miami Ohio",
}  # fmt: skip
_WNBA = {
    "atl": "Atlanta Dream", "chi": "Chicago Sky", "con": "Connecticut Sun", "dal": "Dallas Wings",
    "gs": "Golden State Valkyries", "ind": "Indiana Fever", "la": "Los Angeles Sparks",
    "lv": "Las Vegas Aces", "min": "Minnesota Lynx", "ny": "New York Liberty", "phx": "Phoenix Mercury",
    "sea": "Seattle Storm", "wsh": "Washington Mystics", "tor": "Toronto Tempo", "por": "Portland Fire",
}  # fmt: skip
_SOCCER = {
    187: "LA Galaxy|Los Angeles Galaxy", 9726: "Seattle Sounders|Seattle Sounders FC",
    160: "Paris Saint-Germain|PSG|Paris SG", 132: "Bayern Munich|Bayern|Bayern München",
    382: "Manchester City|Man City", 360: "Manchester United|Man United|Man Utd", 363: "Chelsea",
    367: "Tottenham|Tottenham Hotspur|Spurs", 111: "Juventus", 103: "AC Milan", 110: "Inter Milan|Inter|Internazionale",
    1068: "Atletico Madrid|Atlético Madrid|Atletico", 114: "Napoli", 124: "Borussia Dortmund|Dortmund",
    361: "Newcastle United|Newcastle", 362: "Aston Villa", 20232: "Inter Miami|Inter Miami CF",
    18966: "LAFC|Los Angeles FC",
}  # fmt: skip

#: A mascot stands alone only where no school outside this list has it too: the Sun Belt's
#: Trojans are Troy, and the Mountain West's Rebels are UNLV.
_MASCOTS_OF_ONE_SCHOOL = _bag("""utes wolverines sooners hawkeyes gators seminoles razorbacks jayhawks boilermakers
    cyclones commodores cornhuskers badgers buffaloes hokies wolfpack terrapins hoosiers buckeyes ducks longhorns
    volunteers bluejays midshipmen""") | {
    "crimsontide", "nittanylions", "fightingirish", "tarheels", "sundevils", "hornedfrogs", "redraiders", "bluedevils",
    "fightingillini", "goldengophers", "scarletknights", "greenwave", "blackknights", "redstorm",
}  # fmt: skip
#: Clubs elsewhere go by these too: Internacional, Atletico Mineiro, Newcastle Jets, Arsenal de Sarandi.
_IN_URUGUAY_TOO = {("river", "plate"), ("racing", "club")}
_NAMESAKES_ABROAD = {
    ("inter",),
    ("atletico",),
    ("newcastle",),
    ("barcelona",),
    ("liverpool",),
    ("arsenal",),
    ("everton",),
}

#: Nicknames that one club has and no dictionary does. Without a sport they are enough.
_ONE_CLUBS_NICKNAMES = {
    "celtics", "lakers", "knicks", "76ers", "pistons", "pacers", "timberwolves", "clippers", "trail blazers",
    "yankees", "dodgers", "mets", "phillies", "astros", "orioles", "padres", "cubs", "red sox", "white sox", "blue jays",
    "steelers", "seahawks", "49ers", "buccaneers", "bengals", "packers", "cowboys",
    "canucks", "canadiens", "blackhawks", "maple leafs", "golden knights", "red wings", "blue jackets",
}  # fmt: skip
#: Pro cities where a college plays under the city's name too, beside the schools listed above.
_A_COLLEGE_PLAYS_THERE = {
    ("denver",), ("portland",), ("milwaukee",), ("charlotte",), ("detroit",), ("buffalo",), ("seattle",),
    ("new", "orleans"), ("san", "diego"), ("san", "francisco"), ("st", "louis"), ("las", "vegas"),
}  # fmt: skip


#: Of those, the cities whose college does not play this sport.
_NO_COLLEGE_TEAM = {
    "football": {"denver", "detroit", "milwaukee", "new orleans", "portland", "san francisco", "seattle", "st louis"},
    "hockey": {"buffalo", "detroit", "florida", "pittsburgh", "seattle", "st louis", "utah", "washington"},
    "baseball": {"colorado", "denver", "detroit"},
}

_FULL, _SOLE, _NICK, _BARE = 4, 3, 2, 1
#: A club's whole name followed by one of these is the name of something else.
_NOT_THE_CLUB = _bag("festival drain wave museum convention foundation university hands tribute")


@dataclass(frozen=True)
class Club:
    path: str

    @property
    def league(self) -> str:
        return self.path.split("/", 1)[0]


@dataclass(frozen=True)
class _Mention:
    i: int
    j: int
    clubs: frozenset[Club]


class ClubIndex:
    """Every name a pictured club goes by, and which clubs each name can mean."""

    def __init__(self, logos: Mapping[str, str]) -> None:
        self._names: dict[tuple[str, ...], dict[Club, int]] = {}
        for name, path in logos.items():
            club = Club(path)
            if club.league == "ncaa":
                # "toledo rockets" beside "toledo": with its mascot, a school's name is whole.
                whole = any(name.startswith(f"{other} ") for other, its in logos.items() if its == path)
                self._add(name, club, _FULL if whole else _BARE)
            elif club.league == "soccer":
                self._add_soccer(name, club)
            elif " " not in name or name in _TWO_WORD_NICKNAMES:
                self._add(name, club, _SOLE if name in _ONE_CLUBS_NICKNAMES else _NICK)
            else:
                self._add_pro(name, club)
        for number, names in _SCHOOLS.items():
            school, mascot, *others = names.split("|")
            club = Club(f"ncaa/500/{number}")
            for place in (school, *others):
                # No state has "State" in its name, but "Washington State" is how one is told from D.C.
                alone = place.endswith((" State", " Tech", " A&M")) and place != "Washington State"
                self._add(place, club, _SOLE if alone else _BARE)
                self._add(f"{place} {mascot}", club, _FULL)
            if _fold(mascot) in _MASCOTS_OF_ONE_SCHOOL:
                self._add(mascot, club, _NICK)
        for code, name in _WNBA.items():
            self._add_pro(name, Club(f"wnba/500/{code}"))
        for number, names in _SOCCER.items():
            for name in names.split("|"):
                self._add_soccer(name, Club(f"soccer/500/{number}"))
        self._longest = max(map(len, self._names))
        self.paths = frozenset(c.path for clubs in self._names.values() for c in clubs)

    def _add(self, name: str, club: Club, strength: int) -> None:
        key = tuple(w.fold for w in _words(name))
        clubs = self._names.setdefault(key, {})
        clubs[club] = max(strength, clubs.get(club, 0))

    def _add_soccer(self, name: str, club: Club) -> None:
        self._add(name, club, _BARE)
        self._add(f"CA {name}", club, _BARE)  # Club Atlético: "CA River Plate vs. CA Boca Juniors"

    def _add_pro(self, name: str, club: Club) -> None:
        low = name.lower()
        nick = next((n for n in _TWO_WORD_NICKNAMES if low.endswith(" " + n)), low.rsplit(" ", 1)[-1])
        place = low[: -len(nick)].strip()
        self._add(name, club, _FULL)
        self._add(nick, club, _SOLE if nick in _ONE_CLUBS_NICKNAMES else _NICK)
        # "TOR Maple Leafs": a venue puts before the nickname the code the crest is filed under.
        code = club.path.rsplit("/", 1)[1]
        for said in {code, _OTHER_CODES.get(code, code)}:
            self._add(f"{said} {nick}", club, _FULL)
        for spoken in (place, *_SHORT_PLACES.get(place, ())):
            self._add(f"{spoken} {nick}", club, _FULL)
            self._add(spoken, club, _BARE)
            # How one venue tells two clubs of a city apart: "Los Angeles L", "New York G".
            self._add(f"{spoken} {''.join(w[0] for w in nick.split())}", club, _BARE)

    def _fits(self, club: Club, strength: int, contest: Contest) -> bool:
        if contest.elsewhere:
            return False
        enough = _NICK if contest.some_playoffs else _SOLE
        if club.league == "ncaa":
            if contest.league == "ncaa":
                return True
            if contest.league is not None:
                return False
            return contest.sport in {"football", "basketball"} or (contest.sport is None and strength >= enough)
        if club.league == "wnba":
            if contest.league == "wnba":
                return True
            return (
                contest.league is None
                and contest.sport in {"basketball", None}
                and (strength == _FULL or (contest.women and strength == _NICK))
            )
        # A women's side wears its soccer club's crest. In every other sport it is another club.
        if contest.women and club.league != "soccer" or contest.league not in (None, club.league):
            return False
        if contest.sport is None:
            return strength >= enough
        return contest.sport == _LEAGUE_SPORT.get(club.league)

    def _mentions(self, text: str, contest: Contest) -> list[_Mention]:
        words = _words(text)
        found: list[_Mention] = []
        i = 0
        while i < len(words):
            for size in range(min(self._longest, len(words) - i), 0, -1):
                span = words[i : i + size]
                clubs = self._names.get(tuple(w.fold for w in span))
                if not clubs or not all(w.capital or w.text[0].isdigit() for w in span):
                    continue
                # A venue writes "Miami (FL)".
                if any(text[a.end : b.start].strip() not in {"", "-", "("} for a, b in pairwise(span)):
                    continue
                strongest = max(clubs.values())
                after = words[i + size] if i + size < len(words) else None
                longer = (
                    bool(after) and after.fold in _NOT_THE_CLUB
                    if strongest == _FULL
                    else _part_of_a_longer_name(text, words, i, i + size) or (bool(after) and after.fold == "bowl")
                )
                plain = tuple(w.fold for w in span[len(span) > 1 and span[0].text == "CA" :])
                if (contest.abroad and plain in _NAMESAKES_ABROAD) or (contest.uruguay and plain in _IN_URUGUAY_TOO):
                    longer = True
                fit = () if longer else (c for c, s in clubs.items() if self._fits(c, s, contest))
                found.append(_Mention(i, i + size, frozenset(fit)))
                i += size
                break
            else:
                i += 1
        return found

    def without_names(self, title: str) -> str:
        """The title with its leagues and clubs taken out: "Big West" and "Real Madrid" are nobody."""
        rest = title
        for _, _, pattern in _LEAGUE_RES:
            rest = pattern.sub("it", rest)
        words, open_contest = _words(rest), Contest()
        for mention in reversed(self._mentions(rest, open_contest)):
            i, j = mention.i, mention.j
            if not _part_of_a_longer_name(rest, words, i, j):
                rest = f"{rest[: words[i].start]}it{rest[words[j - 1].end :]}"
        return rest

    def of_option(self, text: str | None, contest: Contest) -> tuple[bool, Club | None, bool]:
        """``(is it a name we know, whose it is, is it only a place)`` for an option such as the leader.

        The club has to be the whole option: "Georgia beats Utah" is Georgia's, and
        "Georgia vs Utah" is nobody's.
        """
        raw = re.sub(r"^(?:AFC|NFC|AL|NL)\s*:\s*", "", (text or "").strip())
        raw = re.sub(r"\s*\([^()]*%[^()]*\)$", "", raw)  # "Carolina Hurricanes (94% playoffs)"
        raw = re.split(r"\s+(?:beats?|defeats?|over)\s+", raw, maxsplit=1, flags=re.IGNORECASE)[0]
        words = _words(raw)
        mentions = self._mentions(raw, contest)
        if not mentions:
            return False, None, False
        first = mentions[0]
        inside = range(first.i, first.j)
        extra = [w.fold for n, w in enumerate(words) if n not in inside]
        if any(w not in _OPTION_EXTRAS and not w.isdigit() for w in extra):
            return True, None, False
        if len(first.clubs) != 1:
            return True, None, False
        club = next(iter(first.clubs))
        return True, club, self._names[tuple(w.fold for w in words[first.i : first.j])][club] == _BARE

    def of_title(self, title: str | None, contest: Contest) -> Club | None:
        """The one club a title is about: named first, by a name only it can have."""
        text = title or ""
        words = _words(text)
        contest = self._in_the_shared_sport(text, contest)
        mentions = self._mentions(text, contest)
        if contest.league is None and any(self._is_a_schools_mascot(words[m.i : m.j]) for m in mentions):
            # "Cavaliers" beside "Hokies" are Virginia's, not Cleveland's.
            contest = replace(contest, league="ncaa")
            mentions = self._mentions(text, contest)
        if not mentions:
            return None
        first = mentions[0]
        if len(first.clubs) != 1 or _someone_before(text, words, first.i):
            return None
        club = next(iter(first.clubs))
        if first.i and words[first.i - 1 - (words[first.i - 1].fold == "the")].fold in _AGAINST:
            return None
        if _tied(text, words, first.j) or _someone_after_a_colon(text, words, first.j):
            return None
        span = tuple(w.fold for w in words[first.i : first.j])
        # "Seattle Storm knocks out power" is a club's whole name too, so without a sport it must play.
        unsure = self._names[span][club] == _BARE or contest.sport is None
        if unsure and not _plays(text, words, first.i, first.j):
            return None
        return club

    def _is_a_schools_mascot(self, span: tuple[_Word, ...]) -> bool:
        clubs = self._names[tuple(w.fold for w in span)]
        return {c.league for c in clubs} == {"ncaa"} and max(clubs.values()) > _BARE

    def club_of_leader(self, title: str, contest: Contest, leader: str) -> tuple[bool, Club | None, bool]:
        """``of_option`` for the leader, read beside the other side of a game.

        "Denver at Omaha" says no league. Denver is the Nuggets only when the other side is
        a club of their league, and not when both places have a college that plays too.
        """
        if contest.sport is None:
            # "Atlanta at Las Vegas" could be any sport, and "Atlanta Dream" is one.
            known, club, a_place = self.of_option(leader, contest)
            if club and not a_place:
                return known, club, a_place
        contest = self._in_the_shared_sport(title, contest)
        known, club, a_place = self.of_option(leader, contest)
        if contest.league or not contest.sport or not _PAIRING.search(title):
            return known, club, a_place
        leagues = [name for name, sport in _LEAGUE_SPORT.items() if sport == contest.sport]
        if contest.sport != "soccer":  # no venue lists college soccer, and city names there are MLS clubs
            leagues.append("ncaa")
        clubs: set[Club | None] = set()
        for within in (replace(contest, league=league) for league in leagues):
            sides = [m for m in self._mentions(title, within) if m.clubs]
            if len(sides) < 2:
                continue
            of_a_side = self.of_option(leader, within)[1]
            in_college_too = within.league not in {"ncaa", "soccer"} and all(
                self._a_college_plays_in(tuple(w.fold for w in _words(title)[m.i : m.j]), contest.sport) for m in sides
            )
            clubs.add(None if in_college_too else of_a_side)
        if clubs:
            return known, clubs.pop() if len(clubs) == 1 else None, a_place
        alone = a_place and club is not None and club.league not in {"ncaa", "soccer"}
        return known, None if alone else club, a_place

    def _a_college_plays_in(self, span: tuple[str, ...], sport: str) -> bool:
        if " ".join(span) in _NO_COLLEGE_TEAM.get(sport, ()):
            return False
        return span in _A_COLLEGE_PLAYS_THERE or any(c.league == "ncaa" for c in self._names[span])

    def sport_of(self, title: str) -> str | None:
        """ "Raiders vs. Broncos" under no section is football."""
        return self._in_the_shared_sport(title, Contest()).sport

    def _in_the_shared_sport(self, text: str, contest: Contest) -> Contest:
        """ "Will the Lakers beat the Celtics?" says no sport; only one has both."""
        if contest.sport or contest.elsewhere:
            return contest
        words = _words(text)
        played: dict[frozenset[Club], tuple[Contest, bool]] = {}
        for sport in ("football", "basketball", "baseball", "hockey", "soccer"):
            within = replace(contest, sport=sport)
            sides = [m for m in self._mentions(text, within) if m.clubs]
            if len(sides) > 1:
                # Every league plays in the big cities, and we do not hold every league's crests.
                sure = bool(_COUNTED_IN[sport].search(text)) or any(
                    self._says_more_than_a_city(words[m.i : m.j], m.clubs) for m in sides
                )
                both = frozenset[Club]().union(*(m.clubs for m in sides))
                # Two schools wear the same crests in football and in basketball.
                if all(c.league == "ncaa" for c in both) and not _COUNTED_IN[sport].search(text):
                    within = replace(contest, league="ncaa")
                played.setdefault(both, (within, sure))
        found, sure = next(iter(played.values())) if len(played) == 1 else (contest, False)
        return found if sure else contest

    def _says_more_than_a_city(self, span: tuple[_Word, ...], clubs: frozenset[Club]) -> bool:
        if len(span) > 1 and len(span[-1].text) < 3:
            return True  # "Chicago WS"
        strengths = self._names[tuple(w.fold for w in span)]
        return any(strengths[c] > _BARE or c.league in {"ncaa", "soccer"} for c in clubs)

    def its_section(self, title: str | None, section: str | None, leader: str | None) -> str | None:
        """Some venues file soccer under "football": "Real Madrid vs Barcelona"."""
        if (section or "").strip().lower() != "football" or read_contest(title, section).league:
            return section
        for text in (leader or "", title or ""):
            if any(m.clubs for m in self._mentions(text, Contest(sport="football"))):
                return section
            if any(m.clubs for m in self._mentions(text, Contest(sport="soccer"))):
                return "soccer"
        return section


_AGAINST = _bag("vs v versus against at")
#: "Seattle vs Milwaukee: Total Runs" says its sport by what is counted.
_COUNTED_IN = {
    "football": re.compile(r"\btouchdowns?\b|\b(?:passing|rushing|receiving)\s+yards\b", re.IGNORECASE),
    "basketball": re.compile(r"\brebounds?\b|\bthree-?pointers?\b", re.IGNORECASE),
    "baseball": re.compile(r"\b(?:total|home)\s+runs?\b|\bstrikeouts?\b|\binnings?\b", re.IGNORECASE),
    "hockey": re.compile(r"\bpower[\s-]+plays?\b|\bpuck\s+line\b", re.IGNORECASE),
    "soccer": re.compile(r"\bcorners\b|\bboth\s+teams\s+to\s+score\b", re.IGNORECASE),
}
_PAIRING = re.compile(r"\s(?:vs?\.?|versus|at|@)\s", re.IGNORECASE)
_OPTION_EXTRAS = _bag(
    "the fc cf afc to win wins ml mens women womens men team in by or more points games runs goals ny fl oh pa ca"
)
_ROLE_BEFORE = _bag("will can do does did would could the how if be")
_ROLE_AFTER = _bag("""win wins won beat beats defeat defeats make makes reach reaches advance advances finish finishes
    qualify qualifies clinch clinches sweep sweeps repeat repeats be get gets go lose loses score scores
    cover covers play plays have has to next total exact regular season record manager coach head fire fires hire
    hires sack sacks sell sells sign signs trade trades draft drafts ranked undefeated points top league finishing
    join joins leave leaves
    football basketball baseball college men mens women womens""")
_LEADS = _bag("manager coach owner captain president gm")


def _plays(text: str, words: tuple[_Word, ...], i: int, j: int) -> bool:
    """A place is the club only where a club stands: "Will Boston win", not "held in Boston"."""
    previous = words[i - 1] if i else None
    before = (
        not previous
        or text[previous.end : previous.end + 2] == ": "
        or previous.fold in _ROLE_BEFORE
        or (previous.fold in _NOBODY and previous.capital)
        or (previous.fold == "of" and i > 1 and words[i - 2].fold in _LEADS)
    )
    if j < len(words) and len(words[j].fold) == 1 and text[words[j].end : words[j].end + 1] == ")":
        j += 1  # "Sarmiento (J) be relegated"
    while before and j < len(words) and re.fullmatch(r"20\d\d|\d\d", words[j].text):
        j += 1  # "Notre Dame 2026 Win Total", "Boston 2026-27 regular season wins"
    if not before or j == len(words):
        return before
    after, then = words[j].fold, words[j + 1].fold if j + 1 < len(words) else ""
    if after == "to":
        return then in _ROLE_AFTER  # "Texas Rangers to arrest" are policemen
    return after in _ROLE_AFTER and (after, then) not in {("record", "high"), ("record", "low"), ("record", "heat")}


def _someone_after_a_colon(text: str, words: tuple[_Word, ...], j: int) -> bool:
    """ "Traded to the Lakers: Jane Roe?" is about Jane Roe."""
    colon = text.find(":", words[j - 1].end)
    return colon >= 0 and any(_names_someone(w) for w in words[j:] if w.start > colon)


def _tied(text: str, words: tuple[_Word, ...], j: int) -> bool:
    """Another name is joined on as an equal: "A vs B", "A and B", "A x B", "A-B"."""
    if j >= len(words):
        return False
    k = j
    while k < len(words) and words[k].fold in {"vs", "v", "versus", "and", "or", "x", "at", "the"}:
        k += 1
    if k >= len(words):
        return False
    joint = text[words[j - 1].end : words[k].start]
    # "New York" and "North Korea" open with a word that names nobody by itself.
    other = _names_someone(words[k]) or (words[k].text in _DIRECTIONS and k + 1 < len(words) and words[k + 1].capital)
    return bool(_TIE.fullmatch(joint)) and not joint.isspace() and other


_ASKS_FOR_A_CLUB = re.compile(
    r"\b(?:winners?|champions?|championship|which\s+(?:team|club)|who\s+(?:will\s+)?wins?|outcome|matchup|vs\.?)\b",
    re.IGNORECASE,
)


#: The city that hosts a game, the rain on it, its band and its colours are about no club.
_ABOUT_A_PLACE = re.compile(
    r"\b(?:hosts?|hosted|hosting|location|venue|site|which\s+(?:city|stadium|state)|held)\b", re.IGNORECASE
)
#: "Next expansion city?", but not "Kansas City?".
_ENDS_WITH_CITY = re.compile(r"\bcity\s*\??$")
_WHERE_WILL_IT_BE = re.compile(r"^where\s+will\b.*\bbe(?:\s+(?:played|staged))?\s*\??$", re.IGNORECASE)
_ABOUT_NO_CLUB = re.compile(
    r"\b(?:rain(?:fall|y|s)?|snow(?:fall|y|s)?|temperature|weather|wind\s+chill|half-?time|anthem|headlin\w+|gatorade|"
    r"colou?rs?)\b",
    re.IGNORECASE,
)


_A_HANDICAP = re.compile(r"^\s*(?:\w+\s+)?spread:", re.IGNORECASE)


def _asks_about_a_place(title: str) -> bool:
    return any(pattern.search(title) for pattern in (_ABOUT_A_PLACE, _ENDS_WITH_CITY, _WHERE_WILL_IT_BE))


def club_logo_path(index: ClubIndex, title: str | None, section: str | None, leader: str | None) -> str | None:
    """The path of the one club logo this card may wear, or ``None``.

    The big number on the card is the leader's, so the leader decides. Only when the
    leader is no club at all ("Yes", "9 wins", a coach) does the title's own club count.
    """
    contest = read_contest(title, section)
    if _ABOUT_NO_CLUB.search(title or ""):
        return None
    if leader:
        known, club, a_place = index.club_of_leader(title or "", contest, leader)
        if club and a_place and _asks_about_a_place(title or ""):
            return None
        if club:
            # "Spread: Cowboys (-21.5)" with the Buccaneers ahead: the title says one club and the number another.
            other = index.of_title(title, contest) if _A_HANDICAP.search(title or "") else None
            return club.path if other in (None, club) else None
        if known or _ASKS_FOR_A_CLUB.search(title or ""):
            return None
    club = index.of_title(title, contest)
    return club.path if club else None


def logo_fits(path: str, title: str | None, section: str | None) -> bool:
    """Whether a logo that came with the card can belong to its contest at all."""
    contest = read_contest(title, section)
    league = path.split("/", 1)[0]
    if league in {"countries", "default-team-logo"}:
        return True
    if league == "ncaa":
        return contest.league in (None, "ncaa")
    if league not in _LEAGUE_SPORT:
        return True
    if contest.women and league in {"nfl", "nba", "mlb", "nhl"}:
        return False
    return contest.league in (None, league) and contest.sport in (None, _LEAGUE_SPORT[league])


# --- Countries -------------------------------------------------------------------

#: Names a country shares with a state, a bird or a person. They need a second sign.
_SHARED_NAMES: dict[str, tuple[str, str]] = {
    "georgia": ("ge", r"tbilisi|georgian\s+dream|parliament|prime\s+minister|\beu\b|nato|ossetia|abkhazia"),
    "georgian": ("ge", r"parliament|prime\s+minister|\beu\b|nato|president|dream|election"),
    "jordan": ("jo", r"\bamman\b|king|parliament|prime\s+minister|border|troops|israel|syria|refugees"),
    "chad": ("td", r"n['’]?djamena|parliament|sudan|junta|troops"),
    # With a capital it is the country, except beside what is done with the bird.
    "turkey": (
        "tr",
        (
            r"\b(?:inflation|consumer|lira|central\s+bank)\b|"
            r"^(?!.*\b(?:thanksgiving|trots?|pardon\w*|bowls?|prices?|pounds?|lbs?|dinners?|hunt\w*|farms?|butterball|"
            r"frozen|sandwich\w*|bird\s+flu)\b)"
        ),
    ),
    "guinea": ("gn", r"conakry|junta|parliament|president"),
}
#: Countries the shared flag table does not list, by their ISO 3166 code.
_MORE_COUNTRIES = {
    "afghanistan": "af", "andorra": "ad", "angola": "ao", "armenia": "am", "azerbaijan": "az", "bahamas": "bs",
    "bahrain": "bh", "bangladesh": "bd", "barbados": "bb", "belarus": "by", "belize": "bz", "benin": "bj", "bhutan": "bt",
    "bosnia": "ba", "botswana": "bw", "brunei": "bn", "bulgaria": "bg", "burkina faso": "bf", "burundi": "bi",
    "cambodia": "kh", "chile": "cl", "costa rica": "cr", "cuba": "cu", "cyprus": "cy", "djibouti": "dj",
    "dominican republic": "do", "el salvador": "sv", "equatorial guinea": "gq", "eritrea": "er", "estonia": "ee",
    "eswatini": "sz", "ethiopia": "et", "fiji": "fj", "finland": "fi", "gabon": "ga", "gambia": "gm", "great britain": "gb",
    "britain": "gb", "greece": "gr", "greenland": "gl", "guatemala": "gt", "guyana": "gy", "honduras": "hn",
    "hong kong": "hk", "hungary": "hu", "indonesia": "id", "israel": "il", "kazakhstan": "kz", "kenya": "ke",
    "korea": "kr", "kuwait": "kw", "kyrgyzstan": "kg", "laos": "la", "latvia": "lv", "lebanon": "lb", "lesotho": "ls",
    "liberia": "lr", "libya": "ly", "liechtenstein": "li", "lithuania": "lt", "luxembourg": "lu", "madagascar": "mg",
    "malawi": "mw", "malaysia": "my", "maldives": "mv", "mali": "ml", "malta": "mt", "mauritania": "mr",
    "mauritius": "mu", "moldova": "md", "mongolia": "mn", "montenegro": "me", "mozambique": "mz", "myanmar": "mm",
    "namibia": "na", "nepal": "np", "nicaragua": "ni", "niger": "ne", "north korea": "kp", "northern ireland": "gb",
    "oman": "om", "pakistan": "pk", "palestine": "ps", "papua new guinea": "pg", "peru": "pe", "philippines": "ph",
    "puerto rico": "pr", "rwanda": "rw", "serbia": "rs", "sierra leone": "sl", "singapore": "sg", "slovenia": "si",
    "somalia": "so", "south sudan": "ss", "sri lanka": "lk", "sudan": "sd", "syria": "sy", "taiwan": "tw",
    "tajikistan": "tj", "tanzania": "tz", "thailand": "th", "togo": "tg", "turkmenistan": "tm", "uae": "ae",
    "uganda": "ug", "united arab emirates": "ae", "venezuela": "ve", "vietnam": "vn", "yemen": "ye", "zambia": "zm",
    "zimbabwe": "zw",
}  # fmt: skip
#: And words for what is theirs ("Cuban regime"), beside the caller's own.
_ADJECTIVES = {
    "afghan": "af", "albanian": "al", "algerian": "dz", "angolan": "ao", "argentine": "ar", "argentinian": "ar",
    "armenian": "am", "austrian": "at", "azerbaijani": "az", "bangladeshi": "bd", "belarusian": "by", "belgian": "be",
    "bolivian": "bo", "bosnian": "ba", "bulgarian": "bg", "cambodian": "kh", "cameroonian": "cm", "chilean": "cl",
    "colombian": "co", "congolese": "cd", "croatian": "hr", "cuban": "cu", "cypriot": "cy", "czech": "cz", "danish": "dk",
    "ecuadorian": "ec", "egyptian": "eg", "estonian": "ee", "ethiopian": "et", "filipino": "ph", "finnish": "fi",
    "ghanaian": "gh", "greek": "gr", "guatemalan": "gt", "haitian": "ht", "honduran": "hn", "hungarian": "hu",
    "icelandic": "is", "indonesian": "id", "iraqi": "iq", "ivorian": "ci", "jamaican": "jm", "jordanian": "jo",
    "kazakh": "kz", "kenyan": "ke", "korean": "kr", "kosovar": "xk", "kuwaiti": "kw", "latvian": "lv", "lebanese": "lb",
    "libyan": "ly", "lithuanian": "lt", "malaysian": "my", "malian": "ml", "moldovan": "md", "mongolian": "mn",
    "montenegrin": "me", "moroccan": "ma", "nepali": "np", "nepalese": "np", "nicaraguan": "ni", "nigerian": "ng",
    "nigerien": "ne", "north korean": "kp", "norwegian": "no", "pakistani": "pk", "palestinian": "ps",
    "panamanian": "pa", "paraguayan": "py", "peruvian": "pe", "philippine": "ph", "qatari": "qa", "rwandan": "rw",
    "saudi": "sa", "scottish": "gb-sct", "senegalese": "sn", "serbian": "rs", "singaporean": "sg", "slovak": "sk", "slovakian": "sk",
    "slovenian": "si", "somali": "so", "south african": "za", "sri lankan": "lk", "sudanese": "sd", "swedish": "se",
    "swiss": "ch", "syrian": "sy", "tanzanian": "tz", "thai": "th", "tunisian": "tn", "ugandan": "ug", "emirati": "ae",
    "uruguayan": "uy", "uzbek": "uz", "venezuelan": "ve", "vietnamese": "vn", "welsh": "gb-wls", "yemeni": "ye", "zambian": "zm",
    "zimbabwean": "zw",
}  # fmt: skip
_US_CUE = re.compile(
    r"\b(?:senate|senator|governor|gubernatorial|congress(?:ional)?|house\s+(?:seat|race|district)|district|"
    r"electoral\s+votes?|swing\s+state|republicans?|democrat\w*|primary|psc|midterms?|flip\s+the\s+house|secretary\s+of\s+state|ossoff|warnock|kemp|speaker|thanksgiving|pardon|flips?|"
    r"fbi|runoff|ballots?|election\s+case|"
    r"presidential\s+election\s+20(?:20|24|28|32)|20(?:20|24|28|32)\s+presidential)\b",
    re.IGNORECASE,
)
_UNITED_STATES = {("us",), ("usa",), ("united", "states"), ("america",)}


#: "Will Cuban run" is a surname, and "Indian tribes" are not India's.
_NOT_A_NATION_BEFORE = _bag(
    """run runs win wins be buy buys sell sells say says join joins leave leaves out tribes tribal casino
    announce announces enter enters endorse endorses declare declares drop drops back backs"""
)


#: The Korean War and a Korean peace have two sides.
_OF_BOTH_KOREAS = _bag("war peninsula unification reunification armistice dmz")


def _only_looks_like_a_nation(words: tuple[_Word, ...], i: int, j: int, adjectives: Mapping[str, str]) -> bool:
    name = " ".join(w.fold for w in words[i:j])
    after = words[j].fold if j < len(words) else ""
    if name in {"panama", "jersey"} and _CITIES.search(" ".join(w.text for w in words[i:])):
        return True  # in Florida, and in New Jersey
    if name == "polish" and words[i].text != "Polish" or name in {"swiss", "danish"} and after in {"cheese", "army"}:
        return True
    both_koreas = name in {"korea", "korean"} and after in _OF_BOTH_KOREAS
    if both_koreas or (name == "south korea" and i > 1 and words[i - 2].fold == "north"):
        return True
    an_adjective = (name in adjectives or name in _ADJECTIVES) and not (nation_iso(name) or name in _MORE_COUNTRIES)
    return an_adjective and after in _NOT_A_NATION_BEFORE


#: What a state has, and a surname is not: "Mexico Legislative Election", "Japan PM".
_OF_A_STATE = _bag(
    """pm vp mp mps local municipal legislative interior foreign affairs finance defense defence chief staff
    speaker justice constitution constitutional chamber representatives diet sejm taoiseach dail duma lok liberals
    conservatives greens nuke leader leaders premier provincial regional snap federal economy embassy ambassador navy army
    parliament"""
)
#: Countries that people are named after: "Israel Adesanya", "Chad Bianco", "Kenya Moore".
_ALSO_A_FIRST_NAME = _bag("israel jordan chad india kenya georgia america cuba ireland cyprus chile malta mali")
#: "Georgia Tech", "India Pale Ale", "Panama Canal": a thing, and not the country.
_A_THING = _bag("tech pale inn grand gp open nut taipei") | _bag(
    "canal strait sea gulf airport bridge railway award trophy delta river valley"
)
#: "New Mexico" is no Mexico, and a "New Spanish minister" is Spanish.
_NEW_ONES = _bag("mexico england guinea jersey")
_HAS_ITS_OWN_VOTE = _bag("""election elections government parliament vote votes coalition cabinet presidency referendum
    congress senate assembly runoff""")


def _the_country_itself(text: str, words: tuple[_Word, ...], i: int, j: int) -> bool:
    """``words[i:j]`` is the country, and no part of "New Mexico", "Mark Cuban" or "Israel Adesanya"."""
    if i and _SPACE.fullmatch(text[words[i - 1].end : words[i].start]):
        before = words[i - 1]
        # "SPD German coalition": a party's letters are no first name.
        a_name = _names_someone(before) and not before.text.isupper() and before.fold not in _OF_A_STATE
        # "Gouin Quebec election": a province's vote, and the district it is held in.
        if " ".join(w.fold for w in words[i:j]) in _PROVINCES and _its_own_vote(words, j):
            a_name = False
        a_part = before.text in _DIRECTIONS and (before.text != "New" or words[i].fold in _NEW_ONES)
        if a_name or a_part:
            return False
    if j < len(words) and _SPACE.fullmatch(text[words[j - 1].end : words[j].start]):
        after = words[j]
        if after.capital and (after.fold in _A_THING or after.text == "State"):
            return False
        a_name = _names_someone(after) and not after.text.isupper() and after.fold not in _OF_A_STATE
        name = " ".join(w.fold for w in words[i:j])
        an_adjective = not (nation_iso(name) or name in _MORE_COUNTRIES or name in _SHARED_NAMES)
        if a_name and (an_adjective or words[i].fold in _ALSO_A_FIRST_NAME):
            return False  # "French Hill", "Israel Adesanya"
    return True


def _its_own_vote(words: tuple[_Word, ...], j: int) -> bool:
    """ "Will Likud win the next Israeli election?" is Israel's card: a party has no picture."""
    for word in words[j : j + 3]:
        if word.fold in _HAS_ITS_OWN_VOTE:
            return True
        if word.fold not in _NOBODY | _OF_A_STATE:
            return False
    return False


#: Central banks that go by a name of their own. "Bank of Japan" is read as any country is.
_CENTRAL_BANKS = {
    "fed": "us", "fomc": "us", "federalreserve": "us", "ecb": "eu", "europeancentralbank": "eu",
    "bankofengland": "gb", "boe": "gb", "rba": "au", "rbnz": "nz", "riksbank": "se", "norgesbank": "no",
    "banxico": "mx", "snb": "ch", "swissnationalbank": "ch", "tcmb": "tr", "cbrt": "tr", "boj": "jp", "pboc": "cn",
    "rbi": "in", "copom": "br", "selic": "br", "bankindonesia": "id",
}  # fmt: skip
_CENTRAL_BANK = re.compile(
    r"\b(?:Fed|FOMC|Federal\s+Reserve|ECB|European\s+Central\s+Bank|Bank\s+of\s+England|BOE|BoE|RBA|RBNZ|Riksbank|"
    r"Norges\s+Bank|Banxico|SNB|Swiss\s+National\s+Bank|TCMB|CBRT|BOJ|BoJ|PBOC|PBoC|RBI|Copom|Selic|Bank\s+Indonesia)\b|"
    r"\b(?:(?:Reserve|National|People['’]s)\s+)?Bank\s+of\s+(?:the\s+)?(?P<of>[A-Z]\w+(?:\s+[A-Z]\w+)?)|"
    r"\b(?P<theirs>[A-Z]\w+)\s+(?:National|Central)\s+Bank\b"
)


#: What only a central bank does. "Royal Bank of Canada" has earnings, and "4.7M BOE" are barrels.
_SETS_RATES = re.compile(
    r"\b(?:rates?|cuts?|hikes?|holds?|pauses?|rais\w+|lowers?|decisions?|decides?|basis\s+points?|bps|meetings?|polic\w+|"
    r"governor|inflation|repo|easing|tightening|interven\w+|statement|press\s+conference|minutes|reserves|print\w*)\b",
    re.IGNORECASE,
)
_A_COMMERCIAL_BANK = re.compile(
    r"\b(?:Royal|Commonwealth|Commercial|Agricultural|Construction|State|Union|Punjab)\s+(?:National\s+)?Bank\b|"
    r"\(\$?[A-Z]{1,5}\)|\b(?i:earnings|share\s+price|stock|dividend|acquir\w+|merg\w+|layoffs?|up\s+or\s+down|lay\s+off)\b"
)
_NEEDS_A_RATE = re.compile(r"Bank|BOE|RBI")


def central_bank(title: str | None, leader: str | None, adjectives: Mapping[str, str]) -> str | None:
    """Whose central bank a card is about: a flag code, ``"eu"``, ``""`` for none above the others, or ``None``.

    The leader has the big number. Without one, the bank named first is the subject, unless
    the next is its equal: "Fed vs. BOJ", "the Fed and the ECB".
    """
    text = title or ""
    found = [(m, code) for m in _CENTRAL_BANK.finditer(text) if (code := _bank_code(m, text, adjectives))]
    if _A_COMMERCIAL_BANK.search(text) or not _SETS_RATES.search(text):
        found = [(m, code) for m, code in found if not _NEEDS_A_RATE.search(m[0])]
    if len({code for _, code in found}) < 2:
        return found[0][1] if found else None
    if ahead := _CENTRAL_BANK.fullmatch((leader or "").strip()):
        return _bank_code(ahead, text, adjectives) or ""
    first, second = found[0][0], found[1][0]
    return "" if _TIE.fullmatch(text[first.end() : second.start()]) else found[0][1]


def _bank_code(match: re.Match[str], text: str, adjectives: Mapping[str, str]) -> str | None:
    if code := _CENTRAL_BANKS.get("".join(w.fold for w in _words(match[0]))):
        return code
    words = tuple(w.fold for w in _words(match["of"] or match["theirs"] or ""))
    return next((c for n in range(len(words), 0, -1) if (c := _country_code(words[:n], text, adjectives))), None)


#: A share index of one country, named by what it is called there.
_EXCHANGES = {
    "nikkei": "jp", "topix": "jp", "ftse": "gb", "dax": "de", "cac": "fr", "ibex": "es", "aex": "nl", "smi": "ch",
    "hang seng": "hk", "kospi": "kr", "sensex": "in", "nifty": "in", "asx": "au", "tsx": "ca", "csi": "cn",
    "shanghai composite": "cn", "ibovespa": "br", "bovespa": "br", "merval": "ar", "taiex": "tw",
}  # fmt: skip
_EXCHANGE = re.compile(
    r"\b(?:Nikkei|TOPIX|FTSE|DAX|CAC|IBEX|AEX|SMI|Hang\s+Seng|KOSPI|Sensex|SENSEX|Nifty|NIFTY|ASX|TSX|CSI(?=\s?300)|"
    r"Shanghai\s+Composite|IBOVESPA|Ibovespa|Bovespa|Merval|MERVAL|TAIEX)\b"
)


def exchange_country(title: str | None) -> str | None:
    """The flag code of the one country whose share index a title is about: "How high will the Nikkei 225 get?"."""
    codes = {_EXCHANGES[" ".join(m[0].lower().split())] for m in _EXCHANGE.finditer(title or "")}
    return codes.pop() if len(codes) == 1 else None


def title_country(title: str | None, adjectives: Mapping[str, str]) -> str | None:
    """The one country a title is about, as a flag code, or ``None``.

    ``adjectives`` carries words such as "israeli" beside the names in the flag table.
    """
    text = title or ""
    if re.search(r"\bcombo\b", text, re.IGNORECASE):
        return None  # "Brazil President, Israel PM & U.S. Senate combo"
    if is_an_act_of_congress(text):
        return None
    words = _words(text)
    for i in range(len(words)):
        for size in (3, 2, 1):
            span = words[i : i + size]
            if len(span) < size or not span[0].capital:
                continue
            fold = tuple(w.fold for w in span)
            code = _country_code(fold, text, adjectives)
            if code is None:
                continue
            if _only_looks_like_a_nation(words, i, i + size, adjectives):
                return None
            if i > 1 and words[i - 1].fold == "to" and words[i - 2].fold in {"ambassador", "envoy"}:
                return None  # the card is about who is sent
            ours = _the_country_itself(text, words, i, i + size)
            # "Victoria, Australia" is one place, and it is in Australia.
            within = i == 1 and text[words[0].end : words[1].start].strip() == ","
            if any(w.fold in _ARMED_GROUPS for w in words[:i]):
                return None  # "Will Hezbollah target Israel?" is Hezbollah's move
            first = (
                within
                or _opens_with_what_happens(words[:i])
                or not any(_names_someone(w) and w.fold not in _WORDS_OF_A_CONTEST for w in words[:i])
                or _in_the_office_of(words, i)
                or _its_own_vote(words, i + size)
            )
            return code if code and ours and first and not _tied(text, words, i + size) else None
    return None


_ARMED_GROUPS = _bag("hezbollah houthi houthis hamas taliban isis rebels")
#: What happens in a country, or to it: "Coup in Venezuela", "Airstrikes on Iran".
_WHERE_IT_HAPPENS = _bag("in on of against near inside over")


def _opens_with_what_happens(before: tuple[_Word, ...]) -> bool:
    """One plain word opens the title, so its capital is the sentence's and not a name's."""
    return (
        len(before) > 1
        and before[-1].fold in _WHERE_IT_HAPPENS
        and not any(w.capital for w in before[1:])
        and not (_ABROAD.search(before[0].text) or _WASHINGTON.search(before[0].text))
    )


def _in_the_office_of(words: tuple[_Word, ...], i: int) -> bool:
    """ "A out as president of Ukraine" is about Ukraine's office, though A comes first."""
    for word in reversed(words[:i]):
        if word.fold == "as":
            return True
        if word.fold not in _NOBODY | _OF_A_STATE:
            return False
    return False


_ABROAD = re.compile(
    r"\b(?:eu|european\s+union|brexit|kremlin|knesset|bundestag|lok\s+sabha|vatican|pope|papal|nato|hamas|hezbollah|"
    r"houthis?|gaza|london|paris|berlin|moscow|beijing|kyiv|tokyo|brussels|congo|scottish|welsh|catalan|european|eurozone|"
    r"house\s+of\s+(?:lords|commons)|online\s+safety\s+act|taoiseach|duma|sejm|diet|who\s+director-general|secretary-general|"
    # Only other countries have these.
    r"prime\s+ministers?|first\s+minister|parliament(?!arian)\w*|chancellor|monarch\w*|abdicat\w*|no[-\s]confidence|"
    r"leaders?\s+(?:out\s+of\s+power|(?:will\s+)?leave\s+office)|"
    r"snap\s+(?:elections?|polls?|vote)|by-?elections?|federal\s+election|assisted\s+dying|"
    r"coalition(?=\s+(?:government|talks|agreement|deal|partners?|collapses?))|(?:governing|ruling|grand)\s+coalition|"
    r"(?:left|right)-wing\s+primary|cent(?:re|er)-(?:left|right)\s+primary|(?-i:LR)\s+(?:presidential\s+)?primary|"
    # Parties.
    r"likud|bjp|afd|cdu|csu|spd|ldp|ndp|snp|psoe|kmt|dpp|akp|chp|pvv|morena|plaid\s+cymru|tory|tories|labour|reform\s+uk|"
    r"(?:liberal|social|christian|free)\s+democrats|one\s+nation|colorado\s+party|international\s+congress|"
    # Leaders, and those who would be.
    r"macron|starmer|badenoch|farage|burnham|rayner|streeting|sunak|corbyn|merz|scholz|weidel|le\s+pen|bardella|attal|"
    r"bayrou|lecornu|zelensky+|yermak|putin|medvedev|lavrov|lukashenko|netanyahu|lapid|gantz|ben[-\s]gvir|smotrich|"
    r"abbas|khamenei|pezeshkian|erdo[gğ]an|imamo[gğ]lu|al-sharaa|assad|bin\s+salman|sisi|modi|sharif|imran\s+khan|hasina|"
    r"xi\s+jinping|kim\s+jong|takaichi|ishiba|kishida|yoon|lee\s+jae|marcos|duterte|prabowo|anwar|shinawatra|suu\s+kyi|"
    r"albanese|dutton|luxon|hipkins|ardern|carney|trudeau|poilievre|freeland|meloni|salvini|s[aá]nchez|feij[oó]o|orb[aá]n|"
    r"magyar|tusk|nawrocki|fico|babi[sš]|vu[cč]i[cć]|mitsotakis|frederiksen|kristersson|wilders|jetten|rutte|"
    r"von\s+der\s+leyen|kallas|sheinbaum|amlo|l[oó]pez\s+obrador|milei|kirchner|macri|massa|lula|bolsonaro|moraes|petro|"
    r"cepeda|maduro|machado|boric|kast|boluarte|fujimori|noboa|bukele|d[ií]az-canel|ramaphosa|zuma|tinubu|ruto|museveni)\b",
    re.IGNORECASE,
)
#: Said of a vote in Britain or India, unless an American office or state stands beside it.
_A_VOTE_ABROAD = re.compile(r"\b(?:general|assembly)\s+elections?\b", re.IGNORECASE)
_AN_AMERICAN_VOTE = re.compile(
    r"\b(?:senate|house|president\w*|governor|trump|republicans?|democrats?|gop|20(?:20|24|28|32))\b", re.IGNORECASE
)
_STATES = re.compile(
    r"\b(?:Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Hawaii|Idaho|Illinois|"
    r"Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|"
    r"Montana|Nebraska|Nevada|New\s+(?:Hampshire|Jersey|Mexico|York)|(?:North|South)\s+(?:Carolina|Dakota)|Ohio|"
    r"Oklahoma|Oregon|Pennsylvania|Rhode\s+Island|Tennessee|Texas|Utah|Vermont|Virginia|Wisconsin|Wyoming)\b"
)


def _may_be_the_country(text: str, words: tuple[_Word, ...], i: int, j: int) -> bool:
    """A looser test than ``_the_country_itself``: "Reform UK" bars the Capitol, "New Mexico" does not."""
    a_surname = (words[i].fold in _ALSO_A_FIRST_NAME or words[i].fold == "cuban") and not _the_country_itself(
        text, words, i, j
    )
    return not a_surname and not (i and words[i - 1].text in _DIRECTIONS)


def names_another_country(title: str | None, adjectives: Mapping[str, str]) -> bool:
    """Whether anything in the title is abroad, so no American landmark can stand for it."""
    text = title or ""
    a_vote_abroad = _A_VOTE_ABROAD.search(text) and not (
        _AN_AMERICAN_VOTE.search(text) or names_an_american_place(text)
    )
    if _ABROAD.search(text) or a_vote_abroad:
        return True
    words = _words(text)
    for i in range(len(words)):
        for size in (3, 2, 1):
            span = words[i : i + size]
            if len(span) < size or not span[0].capital or not _may_be_the_country(text, words, i, i + size):
                continue
            code = _country_code(tuple(w.fold for w in span), text, adjectives)
            if _only_looks_like_a_nation(words, i, i + size, adjectives):
                continue
            if code not in (None, "", "us"):
                return True
            if code == "" and not _US_CUE.search(text):
                return True
    return False


_CITIES = re.compile(
    r"\b(?:Atlanta|Austin|Boston|Chicago|Dallas|Denver|Detroit|Houston|Las\s+Vegas|Los\s+Angeles|Miami|Minneapolis|"
    r"New\s+Orleans|Oakland|Philadelphia|Phoenix|Pittsburgh|Portland|San\s+(?:Diego|Francisco|Jose|Antonio)|Seattle|NYC|"
    r"Nashville|Memphis|Cleveland|Columbus|Cincinnati|Baltimore|Milwaukee|Charlotte|Raleigh|Tampa|Orlando|Jacksonville|"
    r"Sacramento|Omaha|Tulsa|Albuquerque|Tucson|Buffalo|St\.?\s+(?:Louis|Paul)|(?:Kansas|Oklahoma|Jersey)\s+City|Newark|"
    r"Panama\s+City(?=\s+Beach\b|,?\s+(?:Florida|FL)\b|\s+(?i:mayor)))\b|"
    r"\b[A-Z]{2}-\d{1,2}\b|"
    r"\b(?:A[KLRZ]|C[AOT]|DE|FL|GA|HI|I[ADLN]|K[SY]|LA|M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[AT]|W[AIVY])\s+"
    r"(?:Governor|Gubernatorial|Senate|House|Mayor|Supreme|Attorney|Secretary|Primary|Redistricting)\b"
)
#: What only Washington has.
_WASHINGTON = re.compile(
    r"\b(?:trump|biden|harris|vance|obama|white\s+house|congress(?:ional|man|woman)?|senat(?:e|ors?)|supreme\s+court|"
    r"scotus|house(?!\s+(?:of\s+(?:lords|commons)|prices?|sales?))|federal|united\s+states|americas?|americans?|democrat\w*|"
    r"republicans?|gop|maga|doge|electoral|popular\s+vote|attorney\s+general|shut\s?down|midterms?|filibuster|medicaid|"
    r"medicare|obamacare|aca|social\s+security|epstein\s+(?:files|disclosures)|doj|fbi|cia|nsa|dhs|irs|epa|fcc|ftc|ice|state\s+of\s+the\s+union|"
    r"amendment|speaker|redistricting|debt\s+ceiling|washington|approval\s+rating|insurrection\s+act|hegseth|rubio|"
    r"rfk|kennedy|musk|pentagon|national\s+guard|press\s+secretary|turkey\s+pardons?|which\s+states?|primary|primaries|"
    r"becomes?\s+law|signed\s+into\s+law|reconciliation|fisa|snap\s+benefits|food\s+stamps|usps|uscis|tiktok|voter\s+id|war\s+powers|birthright|"
    r"census|d\.c\.?|dnc|rnc|dccc|dscc|nrcc|nrsc|(?:blue|red)\s+(?:wave|tsunami)|medal\s+of\s+freedom|federally|fed\s+(?:chair|governor)|army|navy|"
    r"20\d\d\s+presidential\s+race|secretary\s+of\s+(?:state|war|defense|labor|the\s+\w+)|"
    r"noem|bondi|lutnick|bessent|patel|gabbard|ratcliffe|burgum|duffy|mcmahon|chavez-deremer|vought|homan|wiles|leavitt|"
    r"waltz|driscoll|alito|sotomayor|kagan|gorsuch|kavanaugh|barrett|clarence\s+thomas|schumer|thune|mcconnell|jeffries|"
    r"balance\s+of\s+power|(?-i:SEC)|pelosi|ocasio-cortez|aoc|newsom|desantis|whitmer|shapiro|pritzker|buttigieg|walz|ramaswamy|"
    r"fetterman|boebert|massie|cornyn|paxton|murkowski|tillis|ossoff|beshear)\b|\bU\.?S\b",
    re.IGNORECASE,
)


def names_an_american_place(title: str | None) -> bool:
    """A U.S. state or city; "Georgia" only beside an American office."""
    text = title or ""
    if any(sign.search(text) for sign in (_STATES, _CITIES, _WASHINGTON_STATE, _LOCAL_OFFICE)):
        return True
    return "Georgia" in text and bool(_US_CUE.search(text))


def is_about_a_seat_in_congress(title: str | None) -> bool:
    """ "Ohio Senate winner?" is for a seat in Washington. Ohio has a senate of its own too."""
    text = title or ""
    # The one in Washington has no districts, and nobody wins "the Virginia Senate" there.
    its_own = _ITS_OWN_SENATE.search(text) or _A_STATES_SENATE.search(text)
    return bool(re.search(r"\bSenate\b|\bCongress", text)) and not its_own


_ITS_OWN_SENATE = re.compile(r"\bstate\s+senate\b|\bsenate\s+district\b", re.IGNORECASE)
_A_STATES_SENATE = re.compile(
    rf"\b(?:win|wins|control|controls|flip|flips|hold|holds|take|keep|majority)\s+(?:(?:of|in)\s+)?the\s+"
    rf"(?:Georgia|{_STATES.pattern})\s+Senate\b(?!\s+(?:\w+\s+)?(?:race|elections?|seat|primary|nomin\w+|runoff|contest)\b)"
)
_AN_ACT_OF_CONGRESS = re.compile(
    r"^(?:Will\s+)?(?:[Tt]he\s+)?(?:U\.?S\.?\s+)?(?:Congress|Senate)\s+(?!party\b|wins?\b)[a-z]"
)


def is_an_act_of_congress(title: str | None) -> bool:
    """ "US Congress blocks arms sale to Israel?" is done in Washington, whomever it is done to."""
    return bool(_AN_ACT_OF_CONGRESS.match(title or ""))


def names_washington(title: str | None) -> bool:
    """Whether the title says something of the federal government's, not only that it names nobody."""
    return bool(_WASHINGTON.search(title or ""))


_LOCAL_OFFICE = re.compile(
    r"\b(?:alderman|sheriff|comptroller|district\s+attorney|DA\s+election|brooklyn|mamdani|hochul)\b", re.IGNORECASE
)
_WASHINGTON_STATE = re.compile(r"\bWashington(?:\s+State\b|(?:\s+State)?\s+(?i:governor|gubernatorial)\b)")


_AN_AMERICAN_LAW = re.compile(
    r"\b(?:bill|(?-i:Act)|ndaa|stimulus|daylight\s+saving|student\s+loans?|reschedul\w+|marijuana|cannabis)\b",
    re.IGNORECASE,
)


#: "the GENIUS Act", "the Online Safety Act": nobody of that name.
_THE_NAME_OF_A_LAW = re.compile(r"\b(?:[Tt]he\s+)?(?:[A-Z][\w’'-]*\s+(?:(?:and|for|of)\s+)?){0,6}(?:Act|NDAA)\b")


_A_CRIME = re.compile(r"\b(?:arrested|jailed|sentenced|convicted|indicted)\b", re.IGNORECASE)


def is_about_washington(title: str | None) -> bool:
    """Read after ``names_another_country``. A name we do not know may be somebody abroad.

    "Will marijuana be rescheduled?" names nobody, and the politics a venue lists without a
    country is American.
    """
    text = title or ""
    words = _words(text)
    if _AN_AMERICAN_LAW.search(text):
        text = _THE_NAME_OF_A_LAW.sub("the", text)
        words = _words(text)[1:]  # "Marijuana rescheduled?" opens with a plain word
    if _WASHINGTON.search(text):
        return True
    return not any(_names_someone(w) for w in words) and not _A_CRIME.search(text)  # "Who will be arrested?"


#: The provinces and states of Canada and Australia, for titles that name one and not the country.
_PROVINCES = (
    dict.fromkeys(
        [
            "british columbia",
            "ontario",
            "alberta",
            "quebec",
            "manitoba",
            "saskatchewan",
            "nova scotia",
            "new brunswick",
        ],
        "ca",
    )
    | dict.fromkeys(["baja california", "baja california sur"], "mx")
    | dict.fromkeys(
        ["south australia", "western australia", "new south wales", "queensland", "tasmania", "northern territory"],
        "au",
    )
)

#: And those whose name is also a person, a dog or a county: only beside an office, and not in America.
#: A city's mayor is its country's, as Chicago's has the American flag. Athens, Dublin, Moscow and
#: Birmingham are also American and are left out.
_PROVINCES_WITH_AN_OFFICE = {
    f"{name.strip()}{kind}": code
    for code, names in {
        "mx": """aguascalientes, campeche, chiapas, chihuahua, coahuila, colima, durango, guanajuato, guerrero, hidalgo,
            jalisco, michoacan, morelos, nayarit, nuevo leon, oaxaca, puebla, queretaro, quintana roo, san luis potosi,
            sinaloa, sonora, tabasco, tamaulipas, tlaxcala, veracruz, yucatan, zacatecas, mexico, guadalajara,
            monterrey""",
        "tw": """taipei, new taipei, taoyuan, taichung, tainan, kaohsiung, keelung, hsinchu, chiayi, changhua, hualien,
            kinmen, lienchiang, miaoli, nantou, penghu, pingtung, taitung, yilan, yunlin""",
        "de": """baden wurttemberg, bavaria, brandenburg, hesse, lower saxony, mecklenburg vorpommern, saarland, saxony,
            north rhine westphalia, rhineland palatinate, saxony anhalt, sachsen, sachsen anhalt, schleswig holstein,
            thuringia, berlin, hamburg, munich, cologne, frankfurt""",
        "au": "victoria, sydney, melbourne, brisbane, perth",
        "gb": "london, greater manchester, west midlands, liverpool, west yorkshire",
        "fr": "paris, marseille, lyon, toulouse, bordeaux",
        "ca": "toronto, montreal, calgary, edmonton, ottawa, winnipeg, mississauga",
        "jp": "tokyo, osaka, kyoto, nagoya",
        "kr": "seoul, busan, incheon",
        "tr": "istanbul, ankara, izmir",
        "es": "madrid, barcelona",
        "it": "rome, milan, naples, turin",
        "pl": "warsaw, krakow",
        "hu": "budapest",
        "br": """sao paulo, rio de janeiro, minas gerais, bahia, parana, ceara, pernambuco, goias, rio grande do sul,
            santa catarina""",
        "ar": "buenos aires",
        "co": "bogota, medellin",
        "pe": "lima",
    }.items()
    for name in names.split(",")
    for kind in ("", " county", " city")  # "Changhua County Magistrate"
}
_PROVINCIAL_OFFICE = re.compile(
    r"\b(?:governor|congress|legislative|parliament\w*|premier|mayor\w*|magistrate|state\s+election|"
    r"minister-president|ministerpr)",
    re.IGNORECASE,
)


def _country_code(span: tuple[str, ...], text: str, adjectives: Mapping[str, str]) -> str | None:
    """A flag code, ``""`` for a name that could be something else, ``None`` for no country."""
    if span in _UNITED_STATES:
        return "us" if span != ("us",) or re.search(r"\bU\.?S\b", text) else None
    name = " ".join(span)
    if name in _PROVINCES:
        return _PROVINCES[name]
    if name in _PROVINCES_WITH_AN_OFFICE and _PROVINCIAL_OFFICE.search(text) and not names_an_american_place(text):
        return _PROVINCES_WITH_AN_OFFICE[name]
    if name in _SHARED_NAMES:
        code, sign = _SHARED_NAMES[name]
        return code if re.search(sign, text, re.IGNORECASE) and not _US_CUE.search(text) else ""
    return nation_iso(name) or _MORE_COUNTRIES.get(name) or adjectives.get(name) or _ADJECTIVES.get(name)


def _faces_a_nation(title: str, fold: str) -> bool:
    """ "Jordan vs Argentina": the other side settles what this one is."""
    sides = _PAIRING.split(title.partition(":")[0])
    return len(sides) == 2 and any(nation_iso(side.strip()) for side in sides if _fold(side) != fold)


def option_country(option: str | None, title: str | None, section: str | None) -> str | None:
    """A national side's flag code when the whole option is its name."""
    contest = read_contest(title, section)
    name = (option or "").strip()
    fold = " ".join(w.fold for w in _words(name))
    asks_for_a_country = bool(re.search(r"\b(?:country|nation|nationality)\b", title or "", re.IGNORECASE))
    if contest.league not in (None, "nation", "other") and not asks_for_a_country:
        return None
    if fold in _SHARED_NAMES:
        plain = contest.league == "nation" or (
            contest.sport == "soccer" and (fold != "jordan" or _faces_a_nation(title or "", fold))
        )
        return _SHARED_NAMES[fold][0] if plain else None
    return nation_iso(name) or _MORE_COUNTRIES.get(fold)


# --- Companies -------------------------------------------------------------------

#: The verified register's key for each company whose own picture we hold.
_COMPANIES: dict[str, tuple[str, ...]] = {
    "quarterly-revenue-meta": ("meta", "meta platforms"),
    "quarterly-revenue-amzn": ("amazon", "amzn"),
    "quarterly-revenue-msft": ("microsoft", "msft"),
    "quarterly-revenue-avgo": ("broadcom", "avgo"),
    "nvidia-headquarters": ("nvidia", "nvda"),
    "coreweave-inc": ("coreweave", "crwv"),
    "openai-inc": ("openai", "chatgpt"),
    "anthropic-pbc": ("anthropic", "claude"),
    "bloomberg-lp": ("bloomberg",),
}
_COMPANY_BY_NAME = {tuple(name.split()): key for key, names in _COMPANIES.items() for name in names}
_TICKER = re.compile(r"\(([A-Z]{1,5})\)")
_COMPANY_SECTIONS = {"", "unknown", "other", "economics", "business", "finance", "tech", "ai", "science"}
_COMPANY_TAIL = _bag("inc corp corporation co ltd llc platforms")
#: The river, the forest and its people, or a study: not the company of that name.
NOT_THE_COMPANY = re.compile(
    r"\bthe\s+amazon\b(?!\s+(?:stock|union|ceo|share|app|store))|"
    r"\bamazon\s+(?:forests?|tree\s+cover|rainfall|dry\s+season|fire\s+season|loses\b.*\bforest|fires\s+(?:set|hit|break|rise|fall))\b|"
    r"\b(?:rainforest|forest\s+loss|burn(?:ed|t)?\s+area|species|river|rio|basin|deforestation|jungle|hectares|wildfires?|drought|dieback|tribes?|tipping\s+point|"
    r"amazon\s+fires\s+(?:exceed|in|above|burn)|meta-?analys[ie]s|(?:michael|mayor)\s+bloomberg|bloomberg\s+(?:run|endorse))\b",
    re.IGNORECASE,
)
_ASKS_FOR_A_COMPANY = re.compile(r"\b(?:which|what)\s+(?:\w+\s+){0,2}compan(?:y|ies)\b", re.IGNORECASE)
_ASKS_WHO = re.compile(r"^who\b", re.IGNORECASE)
#: In a science section "Amazon" is the forest unless the firm's own things are named.
_AMAZON_THE_FIRM = re.compile(
    r"\b(?:aws|stock|shares?|ceo|bezos|jassy|earnings|revenue|kuiper|leo|prime|alexa|drones?|robots?|satellites?|launch\w*|"
    r"deliver\w+|\.com)\b",
    re.IGNORECASE,
)
#: "Will gold outperform Nvidia?" is about gold.
_PASSES = _bag("outperform overtake pass surpass flip beat top exceed dethrone")


def company_key(title: str | None, section: str | None, leader: str | None) -> str | None:
    """The register key of the one company a card is about, or ``None``."""
    text = title or ""
    if (section or "").strip().lower() not in _COMPANY_SECTIONS or NOT_THE_COMPANY.search(text):
        return None
    if (section or "").strip().lower() == "science" and "Amazon" in text and not _AMAZON_THE_FIRM.search(text):
        return None
    if leader:
        name = tuple(w.fold for w in _words(re.sub(r"\([^)]*\)", "", leader)))
        while len(name) > 1 and name[-1] in _COMPANY_TAIL:
            name = name[:-1]
        if name in _COMPANY_BY_NAME:
            return _COMPANY_BY_NAME[name]
        # Somebody else has the big number.
        if _ASKS_FOR_A_COMPANY.search(text) or _ASKS_WHO.search(text):
            return None
    # "hit (LOW) $720" is a side of a price, not a company.
    tickers = {t.lower() for t in _TICKER.findall(text)} - {"low", "high", "us", "ai"}
    if tickers:
        return _COMPANY_BY_NAME.get((tickers.pop(),)) if len(tickers) == 1 else None
    words = _words(text)
    for i in range(len(words)):
        for size in (2, 1):
            span = words[i : i + size]
            if len(span) < size or not all(w.capital for w in span):
                continue
            if key := _COMPANY_BY_NAME.get(tuple(w.fold for w in span)):
                passed = bool(i) and words[i - 1].fold in _PASSES
                alone = not passed and not _part_of_a_longer_name(text, words, i, i + size)
                return (
                    key if alone and not _someone_before(text, words, i) and not _tied(text, words, i + size) else None
                )
    return None


# --- Any other picture -----------------------------------------------------------


def is_the_other_side(title: str | None, leader: str | None, name: str) -> bool:
    """ "Team USA vs World" with World ahead: the big number is not the United States'."""
    text = (title or "").rpartition(": ")[2]
    sides = [_fold_all(side) for side in _PAIRING.split(text)]
    ahead = _fold_all(leader or "")
    return len(sides) == 2 and ahead in sides and name not in ahead


def _fold_all(text: str) -> str:
    return " ".join(w.fold for w in _words(text))


#: A state, or a country before an office, is where somebody is, and no second person.
_A_PLACE_FIRST = re.compile(
    r"\bU\.?S\.?(?=\s)|\b(?:New\s+|North\s+|South\s+|West\s+)?[A-Z][a-z]+(?=\s+(?:leader|president|counties|county)\b)|"
    r"\b(?:Senators|Representatives|Justices)(?=\s+(?:will|vote)\b)"
)


def names_first(title: str | None, name: str, *, a_person: bool = False) -> bool:
    """Whether ``name`` is the title's own subject: no other name stands before or beside it."""
    text = _A_PLACE_FIRST.sub("it", title or "") if a_person else title or ""
    words = _words(text)
    want = tuple(w.fold for w in _words(name))
    size = len(want)
    if not size:
        return False
    for i in range(len(words) - size + 1):
        if tuple(w.fold for w in words[i : i + size]) == want:
            return not _someone_before(text, words, i) and not _tied(text, words, i + size)
    return False


def has_an_equal(title: str | None, name: str) -> bool:
    """ "Will A and B settle?" is about both, and we hold no picture of two."""
    words = _words(title or "")
    want = tuple(w.fold for w in _words(name))
    size = len(want)
    return bool(size) and any(
        tuple(w.fold for w in words[i : i + size]) == want and _tied(title or "", words, i + size)
        for i in range(len(words) - size + 1)
    )


_WORDS_OF_A_CONTEST = _bag(
    """campeonato improved offensive defensive comeback sixth man triple crown matchups slate majors scorers players traded trade
    deadline expansion franchise starters launch launches combo blackout internet quarterbacks bench touchdown
    hamas hezbollah houthis hormuz phase extension agreement missile missiles test tests drone drones hostage hostages
    talks summit resolution act law bill starships dock exam kimi openrouter aws azure
    spacex starship falcon fannie freddie mae mac openai exam humanity
    heavyweight lightweight welterweight middleweight featherweight bantamweight flyweight boxing big tech race both
    picture rotten tomatoes valuable showcase classic arena nino nina scottish chairman sportsperson entertainer executive breakout album song"""
)
#: A thing that is named after somebody, or after a place: "Hank Aaron Award", "Malacca Strait".
_NAMED_AFTER = _bag(
    """award trophy medal classic bowl rivalry challenge invitational man stadium field arena garden dome
    act law tax rule
    park strait canal sea premiership superliga railway bridge airport island islands delta river valley"""
)
_ALSO_A_SURNAME = _bag(
    "king queen pope may march august west north gold silver price close summer winter long short first best"
)


def reads_as_a_full_name(span: str) -> bool:
    """Two words of a name, as against "Total Points", "Most Improved Player" or "Iron Bowl"."""
    return 1 < sum(
        w.capital
        and not w.fold.isdigit()
        and w.fold not in _WORDS_OF_A_CONTEST
        and (w.fold not in _NOBODY or w.fold in _ALSO_A_SURNAME)
        for w in _words(span)
    )


def without_things_named_after(text: str) -> str:
    """ "Hank Aaron Award winner" is no title about Hank Aaron."""
    words = _words(text)
    for j in reversed(range(1, len(words))):
        if words[j].fold not in _NAMED_AFTER or not words[j].capital:
            continue
        i = j
        while i and _names_someone(words[i - 1]) and _SPACE.fullmatch(text[words[i - 1].end : words[i].start]):
            i -= 1
        if i < j:
            text = f"{text[: words[i].start]}it{text[words[j].end :]}"
    return text


#: What only a team does. People reach finals in tennis, so a team sport has to say so first.
_ENDS_A_SEASON = re.compile(
    r"\bfinish(?:es)?\s+(?:in\s+(?:the\s+)?)?(?:top\s+(?:\d+|half|two|three|four|five|six)|bottom|above|below|ahead|last|first|"
    r"second|third|\d+(?:st|nd|rd|th))\b(?!.*\bballon\b)",
    re.IGNORECASE,
)
_A_CLUB_DOES = re.compile(
    r"\brelegated\b|\b(?:reach|make|qualify|advance|clinch)\b.*\b(?:finals?|playoffs?|round|stage|league|postseason|"
    r"quarter-?finals?|semi-?finals?)\b",
    re.IGNORECASE,
)


_THE_SIDE = re.compile(r"Will\s+the\s+(?:[A-Z][\w.-]*\s+){1,3}(?:win|beat|defeat|finish|sweep|score|cover|go|lose)\b")


def without_countries(text: str, adjectives: Mapping[str, str]) -> str:
    """ "Iran Nuke" and "Taiwanese Local" are no people. "Israel Adesanya" is one."""
    words = _words(text)
    for i in reversed(range(len(words))):
        for size in (3, 2, 1):
            span = words[i : i + size]
            if len(span) < size or not span[0].capital:
                continue
            if _country_code(tuple(w.fold for w in span), text, adjectives) and _the_country_itself(
                text, words, i, i + size
            ):
                text = f"{text[: span[0].start]}it{text[span[-1].end :]}"
                break
    return text


def is_about_a_team(title: str | None, sport: str | None) -> bool:
    """ "Will Real Betis reach the quarterfinal?": a team we hold no crest of, and nobody."""
    text = title or ""
    if sport not in _LEAGUE_SPORT.values():
        return False
    # A scorer finishes in a top three too, so only soccer's tables say a club.
    in_a_table = sport == "soccer" and _ENDS_A_SEASON.search(text)
    return bool(_THE_SIDE.match(text) or _A_CLUB_DOES.search(text) or in_a_table)


_SIDE_WORD = r"(?:[^\W\d_a-z]|['’]?\d|&|[dl]['’]|(?:de|del|da|do|di|y|e|und)\b)[\w.'’&-]*"
_A_PAIRING = re.compile(
    rf"^(?:[\w -]+:\s*)?(?:[^\W\d_a-z]|\d)[\w.'’&-]*\s+(?:{_SIDE_WORD}\s+){{0,5}}"
    r"(?:vs?\.?\s+(?:[^\W\d_a-z]|\d)|(?:at|@)\s+[^\W\d_a-z][\w.'’& -]*(?:\bWinner\b|:))"
)


def is_a_pairing(title: str | None) -> bool:
    """ "LG Twins vs Doosan Bears": a game between two sides, whoever they are."""
    return bool(_A_PAIRING.search(title or ""))


def is_only_a_name(title: str | None) -> bool:
    """ "Rain Man" and "Alien: Romulus": capitals, and nothing that asks or counts."""
    text = title or ""
    return not re.search(r"[?\d]|\.\.\.", text) and all(
        w.capital or len(w.text) < 5 or w.fold == "through" for w in _words(text)
    )

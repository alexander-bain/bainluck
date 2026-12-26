"""Canonical terms for comparing a request with precomputed title wordings."""

import re
from .scope import fold

GROUPS = {
    "disclose": "disclosed|disclosure|disclosing|discloses",
    "measure": "measured|measures|measuring|measurement",
    "count": "counting|counted|counts",
    "reach": "reaches|reaching|reached",
    "record": "recorded|records|recording",
    "survive": "survives|survived|surviving|survival",
    "complete": "completes|completed|completing|completion",
    "start": "started|starting|starts|begin|begins|beginning|began",
    "end": "ending|ends|ended",
    "elect": "elects|electing|elected",
    "introduce": "introduces|introduced|introducing|introduction",
    "meet": "meets|meeting|met",
    "trade": "traded|trades|trading",
    "ship": "ships|shipping|shipped",
    "develop": "develops|developed|developing|development",
    "deliver": "delivering|delivers|delivered|delivery|deliveries",
    "publish": "publishes|published|publishing|publication",
    "offer": "offers|offered|offering",
    "lead": "leads|leading|led",
    "move": "moves|moved|moving",
    "run": "runs|ran|running",
    "compete": "competing|competes|competed",
    "receive": "receives|received|receiving",
    "pass": "passing|passed|passes",
    "sell": "sells|sold|selling",
    "allow": "allows|allowing|allowed|permits|permit|permitted",
    "ban": "bans|banning|prohibit|prohibits|prohibiting|banned",
    "sign": "signs|signing|signed",
    "us": "u.s.|u.s.a.|usa|united states|united states of america",
    "uk": "u.k.|britain|united kingdom",
    "uae": "united arab emirates",
    "eu": "european union",
    "un": "united nations",
    "ai": "artificial intelligence",
    "gdp": "gross domestic product",
    "inflation": "inflation rate",
    "ipo": "go public|goes public|going public|initial public offering",
    "leave": "leaves|leaving|left|depart|departs|departing|departure|exit|exits",
    "resign": "step down|steps down|stepping down|resigns|resignation|resigned|quit|quits",
    "removal": "fired|dismissed|firing|removed|dismissal|ousted",
    "close": "shut|shuts|shutting|closes|closed|closure|closing",
    "open": "opened|opens|opening",
    "join": "joins|joining|joined",
    "arrive": "arrives|arrived|arriving",
    "confirm": "confirms|confirming|confirmed|confirmation",
    "nominee": "nominees",
    "nominate": "nomination|nominations|nominated|nominates|nominating|nod|nods",
    "win": "wins|winning|winner|winners|won|takes home|take home|took home|victory|victories",
    "lose": "loses|losing|lost",
    "beat": "defeat|defeated|defeats|beating|beats|beaten|defeating",
    "buy": "buys|buying|bought|acquire|acquires|acquired|acquisition|acquiring|purchased|purchases|purchase",
    "announce": "announced|announces|announcing|announcement|announcements",
    "enter": "enters|entered|entering",
    "launch": "launching|launches|launched|lift off|liftoff",
    "release": "releasing|releases|released|come out|comes out|coming out|came out",
    "land": "lands|landing|landed|touch down|touches down",
    "renew": "renewing|renews|renewed",
    "return": "returns|returning|returned|come back|comes back|coming back|came back",
    "visit": "visits|visiting|visited|travel to|travels to|traveling to|travelling to|trip to|head to|headed to",
    "die": "dies|dying|death|passed away|pass away|killed off|kill off",
    "play": "played|plays|playing",
    "solve": "solves|solving|solved|solution|cracked",
    "price": "prices|priced|costs|cost|costing",
    "transit": "transits|transiting|pass through|passes through|passing through",
    "increase": "go up|goes up|rise|rises|increases|hike|raise|raises|raised",
    "decrease": "go down|goes down|decrease by|drop|drops|fall|falls|cut|cuts|lowered|reduce|reduces",
    "unchanged": "stays flat|stay flat|stay the same|stays the same|remain unchanged|hold steady|no change",
    "rain": "rains|raining|rainfall",
    "snow": "snows|snowing|snowfall",
    "vote": "votes|voting|voted",
    "election": "elections",
    "rate": "rates",
    "case": "cases",
    "prime": "primes",
    "not": "never|no|neither",
    "cancel": "canceled|cancelled|cancels|cancellation|cancelling",
    "delay": "delayed|delays|postpones|postpone|postponed|postponement|delay of",
    "fail": "failure|failures|fails|failed|failing",
    "decline": "declined|refuses|refuse|refused|declines",
    "plan": "planned|plans|planning|intends|intention|intend",
    "request": "asked|asks|ask|requested|requests",
    "deny": "denies|denied|denial",
    "seek": "seeks|seeking|sought",
    "propose": "proposed|proposal|proposes",
    "report": "reports|reported|reporting",
    "attempt": "attempted|attempts|try|tries|tried",
    "approve": "approved|approves|approving|approval",
    "reject": "rejects|rejected|rejection",
    "veto": "vetoes|vetoed",
    "appoint": "appointed|appoints|appointment",
    "file": "files|filed|filing",
    "prevent": "prevents|prevented|stops|stop",
    "eliminate": "eliminates|eliminated|elimination",
    "qualify": "qualifies|qualified|qualification",
}
PHRASES = {a: k for k, v in GROUPS.items() for a in v.split("|")}
PATTERN = re.compile(
    r"(?<!\w)(?:"
    + "|".join(map(re.escape, sorted(PHRASES, key=len, reverse=True)))
    + r")(?!\w)"
)


def clean_text(raw: str) -> str:
    s = fold(raw)
    s = re.sub(r"\b(who|how|what|where|when|it)'s\b", r"\1 is", s)
    s = re.sub(r"\b(?:won't|can't|cannot)\b", "not", s)
    s = re.sub(r"n't\b", " not", s)
    s = re.sub(r"'s\b|(?<=s)'", "", s)
    s = re.sub(r"\b(u)\.([sk])\.?", r"\1\2", s)
    s = re.sub(
        r"\b(?:is|are|was|were) (?:it )?going to (?=(?:visit|win|lose|be|have|announce|play|go|take|do|launch|land|release|leave|resign|rain|snow)\b)",
        " ",
        s,
    )
    s = re.sub(
        r"\bgoing to (?=(?:visit|win|lose|be|have|announce|play|go|take|do|launch|land|release|leave|resign|rain|snow)\b)",
        " ",
        s,
    )
    s = s.replace("&", " and ")
    s = PATTERN.sub(lambda m: PHRASES[m[0]], s)
    return " ".join(s.split())


def plural(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith(("ches", "shes", "xes", "sses")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


SYN = {
    "abolish": "abolished abolishes abolishing abolition",
    "ad": "advert advertisement adverts ads commercial commercials advertisements",
    "admit": "admitted admitting admits admission",
    "adult": "adults",
    "advance": "advancement advances advanced advancing",
    "agency": "agencies",
    "announce": "announces announced announcing announcement",
    "ballot": "ballots",
    "ban": "bans banned banning prohibition prohibit prohibits",
    "candidate": "candidates candidacy",
    "chair": "chairman chairwoman chairperson chairs",
    "company": "companies",
    "complete": "completed completes completing completion",
    "country": "countries",
    "cover": "covers covered covering",
    "death": "deaths",
    "deliver": "delivery deliveries delivering delivered",
    "deploy": "deployment deploys deployed deploying",
    "diagnosis": "diagnoses",
    "disclose": "disclosure disclosed",
    "disease": "diseases",
    "dollar": "dollars",
    "east": "eastern",
    "economy": "economies",
    "elect": "elected electing elects",
    "employee": "employees",
    "enact": "enacts enacted enacting enactment",
    "end": "finish finishes ending ended finished ends",
    "express": "expresses expressed expressing",
    "film": "movie movies films",
    "goal": "goals",
    "guide": "guidance guides guided guiding",
    "high": "highest maximum max",
    "hire": "hired hires hiring",
    "hospital": "hospitals",
    "hospitalization": "hospitalizations hospitalisations hospitalisation",
    "hq": "headquarters",
    "index": "indices indexes",
    "induct": "induction inducted inducts",
    "industry": "industries",
    "infection": "infections",
    "invest": "invests investing invested investment",
    "kid": "child children kids",
    "language": "languages",
    "launch": "launches launching launched",
    "lead": "leads leading led leader leaders",
    "loss": "losses",
    "low": "lowest minimum min",
    "man": "men mens",
    "measure": "measures measured measuring",
    "merge": "merger merges merged merging mergers",
    "nominate": "nominee nominees",
    "north": "northern",
    "official": "officials",
    "open": "opening opened opens",
    "opinion": "opinions",
    "party": "parties",
    "passenger": "passengers",
    "payment": "payments",
    "payout": "payouts",
    "percentage": "percent pct",
    "person": "people persons",
    "playoff": "playoffs",
    "policy": "policies",
    "prelim": "preliminary preliminaries",
    "price": "pricing prices priced costs cost",
    "produce": "produces producing produced production",
    "profit": "profits",
    "project": "projects projected projection projections",
    "promote": "promotion promoted promotes promoting",
    "provide": "provides provided providing provision",
    "pt": "point points pts",
    "publish": "published publishes publishing publication",
    "qualify": "qualified qualifies qualification qualifying",
    "rank": "rankings ranking ranks ranked rated",
    "rate": "rates",
    "rating": "ratings",
    "reach": "attain achieve hit hits reach reaches reached",
    "relaunch": "relaunched relaunching relaunches",
    "release": "released releases releasing",
    "relegate": "relegation relegated relegates relegating",
    "relocate": "move relocation shift relocated moves moving shifted",
    "remove": "removing removes",
    "replace": "replaced replaces replacing replacement",
    "report": "reported reporting reports",
    "representative": "representatives",
    "residence": "residences",
    "resign": "resignation resigns resigned resigning",
    "restore": "restored restoration restores",
    "restrict": "restricts restricting restriction restricted restrictions",
    "retire": "retirements retirement retires retiring retired",
    "revenue": "revenues",
    "reviewer": "critic critics reviewers",
    "rise": "risen rising",
    "run": "runs running ran",
    "script": "screenplay screenplays scripts",
    "seat": "seats",
    "senator": "senators",
    "solve": "solves solved solution",
    "south": "southern",
    "start": "begin beginning begun begins started starts",
    "stock": "stocks",
    "suspend": "suspension suspended suspending suspends",
    "td": "touchdown touchdowns tds",
    "temp": "temperature temperatures temps",
    "test": "testing tested tests",
    "transfer": "transferred transferring transfers",
    "tv": "television",
    "visit": "trip visits visits visiting",
    "voter": "voters",
    "west": "western",
    "win": "champ champion champs victor",
    "woman": "women womens",
    "worker": "workers",
    "yard": "yards yd yds",
}
TERMS = {a: k for k, v in SYN.items() for a in v.split()}


def tokens(s: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", s))


def canonical(w: str) -> str:
    return TERMS.get(w, w)


def transform(s: str) -> str:
    s = fold(s)
    s = re.sub(r"(?<=\w)[-‐‑](?=[a-z])", " ", s)
    s = re.sub(r"(?<=[a-z])'(?=[a-z]{2,}\b)", "", s)
    s = re.sub(r"\b([a-z])\.(?=[a-z]\.)", r"\1", s)
    s = re.sub(
        r"\b(?:get|gets|got|earn|earns|receive|receives|win|wins) (?:a |the )?(?:nomination|nod)\b",
        "nominate",
        s,
    )
    s = re.sub(r"\b(?:make|makes|made) (?:an? |the )?announcement\b", "announce", s)
    s = re.sub(
        r"\b(?:get|gets|getting|got|make|made|makes) (?:it )?(?:in)?to (?:the )?(?=(?:quarter|semi|grand |last |next )?(?:round|final|playoff))",
        "advance ",
        s,
    )
    s = re.sub(
        r"\b(?:take|takes|taking) (?:home )?(?:the )?(?=title|cup|crown|prize|award|championship)",
        "win ",
        s,
    )
    s = re.sub(
        r"\b(?:head|headed|heading|travelling|traveling|travels?) (?:for|to)\b",
        "visit",
        s,
    )
    s = re.sub(r"\b(?:go|goes|going|went) (?:back )?to (?:the )?polls\b", "election", s)
    s = re.sub(r"\b(?:kick|kicks|kicking) off\b", "start", s)
    s = re.sub(r"\b(?:steps?|stepping) (?:aside|down)\b", "resign", s)
    s = re.sub(r"\b(?:(?:make|makes|making) (?:a |the )?)?comeback\b", "return", s)
    s = re.sub(r"\b(?:heads? |headed )?back (?:at|in|to)\b", "return ", s)
    s = re.sub(r"\b(?:get|gets|got) (?:rid of|removed)\b", "removal", s)
    s = re.sub(
        r"\b(?:in|at) (?:a |an |the )?(?:price|level|value|amount) of\b", "at", s
    )
    s = re.sub(r"\b(?:goes|going|go) (?:into|in) effect\b", "effective", s)
    s = re.sub(r"\b(?:goes|going|go) (?:on )?sale\b", "available", s)
    s = re.sub(r"\b(?:make|makes|making) (?:an |a )?appearance\b", "appear", s)
    s = re.sub(r"\b(?:comes?|coming) (?:in )?first\b", "win", s)
    s = re.sub(
        r"\b(?:put|puts|putting) (?:out|forth) (?:an? )?statement\b", "statement", s
    )
    s = re.sub(
        r"\b(?:receive|receives|receive[d]|earn|earns|earned) (?:an? )?nomination\b",
        "nominate",
        s,
    )
    s = clean_text(s)
    return " ".join(canonical(w) for w in tokens(s))


TALK = set(
    """a an the do does did is are am be being been was were has have had will would could should can
may might must of on for from to at in with by as about during into its his her their your it they you i
that there this if what who whom whose which when where how chance chances odds likelihood likely probability
possible please tell me find looking know whether any get gets getting got going gonna happen happens""".split()
)


def family(w: str) -> str:
    # Only inflect known common nouns. A surname ending in s is never shortened.
    return plural(w) if plural(w) in COMMON else w


COMMON = set(
    "case league book film seat player season game title user market award person line month week hour day team role target goal age unit company sale price job visitor entry position release match win event device project ticket contract office choice ballot country order flight ship election rank region holiday level rider final route election song name problem phase quarter episode result".split()
)

"""
Futures market sport categorization and cross-source matching.

Uses a hybrid approach:
1. Pattern matching rules (fast, free, deterministic)
2. LLM fallback for edge cases (smart, cached)

Also provides:
- League detection (detect_league)
- Season detection (detect_season)
- Canonical market key computation (compute_canonical_market_key)
"""

import re
import logging
from datetime import datetime
from typing import Optional, Sequence

logger = logging.getLogger(__name__)

# `app.services.llm` is imported INSIDE `categorize_market`, not here, and that
# is load bearing rather than a style choice.
#
# `app/utils/__init__.py` imports this module eagerly, so a module-scope
# `from app.services import llm` put the ENTIRE service layer — and through
# `app/services/database.py`, SQLAlchemy, asyncpg, pydantic and httpx — behind
# every single `import app.utils.<anything>`. Measured 2026-08-29: with this one
# import deferred, the whole `app.utils` package imports with ZERO third-party
# packages loaded; with it at module scope, fourteen.
#
# That cost was invisible while every consumer was a Heroku dyno with the
# requirements installed. It stopped being invisible when the CERT-430 specimen
# producer (`scripts/emit_comparison_specimen.py`) had to run under the bare
# interpreter on the frontend CI runner, which installs none of them. The
# alternative was making the frontend deploy gate `pip install` the backend
# stack to render one card.
#
# `llm` is used in exactly one function, at call time, so deferring it changes
# nothing but import timing — and the three tests that patch it now patch
# `app.services.llm`, which is where the function looks it up.


# Sport categories with their regex patterns
# Order matters - more specific patterns should come first
SPORT_PATTERNS = [
    # Baseball - Match AL/NL awards, MVP, Cy Young, team names, etc.
    (re.compile(r"\b(mlb|world.series)\b", re.I), "baseball"),
    (re.compile(r"\b(al|nl)\s+(mvp|cy.young|rookie|reliever|hank.aaron|manager|comeback|batting|home.run|era)\b", re.I), "baseball"),
    (re.compile(r"\bcy.young\s+(award|winner)\b", re.I), "baseball"),
    (re.compile(r"\bamerican.league\b", re.I), "baseball"),
    (re.compile(r"\bnational.league\b", re.I), "baseball"),
    (re.compile(r"\bpro.baseball\b", re.I), "baseball"),
    (re.compile(r"\bhome.run.derby\b", re.I), "baseball"),
    (re.compile(r"\b(yankees|red.sox|dodgers|padres|braves|astros|phillies|mets|cubs|cardinals|brewers|guardians|orioles|rays|twins|mariners|blue.jays|diamondbacks|rockies|reds|pirates|royals|athletics|white.sox|marlins|nationals|angels)\b", re.I), "baseball"),
    (re.compile(r"\bbaseball\b", re.I), "baseball"),

    # Football - NFL team names, league, awards
    (re.compile(r"\b(chiefs|ravens|49ers|niners|eagles|cowboys|packers|bills|dolphins|bengals|steelers|chargers|broncos|seahawks|commanders|bears|saints|buccaneers|bucs|falcons|texans|colts|jaguars|titans)\b", re.I), "football"),
    (re.compile(r"\b(nfl|super.bowl)\b", re.I), "football"),
    (re.compile(r"\bcollege.football\b", re.I), "football"),
    (re.compile(r"\bncaaf\b", re.I), "football"),
    (re.compile(r"\bheisman\b", re.I), "football"),
    (re.compile(r"\b(afc|nfc)\s+(championship|winner|east|west|north|south)\b", re.I), "football"),
    (re.compile(r"\bpro.football\b", re.I), "football"),
    # College conferences
    (re.compile(r"\b(acc|sec|big.ten|big.12|big.east|pac.12|pac.10|mountain.west|sun.belt|mac|aac|c.usa)\s+(championship|football|winner)\b", re.I), "football"),
    # College bowl games
    (re.compile(r"\b(rose|sugar|orange|cotton|peach|fiesta|citrus|alamo|holiday|liberty|independence|armed.forces|sun|gator|outback|music.city).bowl\b", re.I), "football"),
    # College Football Playoff
    (re.compile(r"\bcfp\b", re.I), "football"),
    (re.compile(r"\bpro.bowl\b", re.I), "football"),
    # NFL awards
    (re.compile(r"\b(offensive|defensive).player.of.the.year\b", re.I), "football"),
    (re.compile(r"\bnfl.mvp\b", re.I), "football"),

    # Basketball - team names + league names
    (re.compile(r"\b(celtics|lakers|warriors|76ers|sixers|bucks|suns|grizzlies|pelicans|timberwolves|nuggets|cavaliers|clippers|spurs|raptors|knicks|nets|pacers|hornets|wizards|heat|magic|pistons|rockets|trail.blazers|blazers|thunder|mavericks|hawks|bulls)\b", re.I), "basketball"),
    (re.compile(r"\b(nba|ncaab|wnba)\b", re.I), "basketball"),
    (re.compile(r"\bmarch.madness\b", re.I), "basketball"),
    (re.compile(r"\b(eastern|western).conference\b", re.I), "basketball"),
    (re.compile(r"\bpro.basketball\b", re.I), "basketball"),
    (re.compile(r"\b(final.four|sweet.sixteen|sweet.16|elite.eight|elite.8)\b", re.I), "basketball"),
    (re.compile(r"\bncaa.tournament\b", re.I), "basketball"),
    # NBA awards
    (re.compile(r"\b(nba.mvp|finals.mvp|nba.finals)\b", re.I), "basketball"),
    (re.compile(r"\b(defensive.player|sixth.man|most.improved|rookie.of.the.year)\b", re.I), "basketball"),
    (re.compile(r"\b(slam.dunk|dunk.contest|three.point.contest)\b", re.I), "basketball"),
    # College basketball conferences
    (re.compile(r"\b(big.east|big.12|acc|sec|big.ten|pac.12).basketball\b", re.I), "basketball"),
    (re.compile(r"\bbasketball\b", re.I), "basketball"),

    # Hockey - NHL, awards, and team names
    (re.compile(r"\b(nhl|stanley.cup)\b", re.I), "hockey"),
    (re.compile(r"\b(hart.trophy|vezina|calder|conn.smythe|norris.trophy|selke|lady.byng|rocket.richard)\b", re.I), "hockey"),
    (re.compile(r"\b(bruins|canadiens|maple.leafs|red.wings|blackhawks|penguins|flyers|islanders|devils|hurricanes|lightning|blue.jackets|senators|sabres|predators|avalanche|canucks|kraken|golden.knights|oilers|flames)\b", re.I), "hockey"),
    (re.compile(r"\bhockey\b", re.I), "hockey"),

    # Monte-Carlo Masters is tennis, not golf — must precede golf "masters" pattern
    (re.compile(r"\bmonte[\s._-]?carlo\b.*\bmasters\b|\batp\b.*\bmasters\b", re.I), "tennis"),
    # Golf - Major championships and tours
    (re.compile(r"\b(pga|masters|british.open|the.open|ryder.cup)\b", re.I), "golf"),
    (re.compile(r"\b(lpga|liv.golf|dp.world)\b", re.I), "golf"),
    (re.compile(r"\bus.women.?s?.open\b", re.I), "golf"),  # US Women's Open (golf)
    (re.compile(r"\bgolf\b", re.I), "golf"),

    # Tennis - Majors and tournaments
    (re.compile(r"\b(wimbledon|french.open|australian.open|atp|wta)\b", re.I), "tennis"),
    (re.compile(r"\b(davis.cup|billie.jean.king.cup|fed.cup|laver.cup)\b", re.I), "tennis"),
    (re.compile(r"\btennis\b", re.I), "tennis"),

    # Soccer - Match Ballon d'Or, PFA, Premier League, etc.
    (re.compile(r"\b(ballon.d.or|pfa.player|epl|premier.league|champions.league|mls|la.liga|bundesliga|serie.a|nwsl)\b", re.I), "soccer"),
    (re.compile(r"\b(major.league.soccer|europa.league|fa.cup|carabao.cup|league.cup|community.shield)\b", re.I), "soccer"),
    (re.compile(r"\b(golden.boot|golden.ball|golden.glove)\b", re.I), "soccer"),  # Soccer awards
    (re.compile(r"\bworld.cup\b(?!.*college)", re.I), "soccer"),
    (re.compile(r"\bworld.cup.qualifier\b", re.I), "soccer"),
    (re.compile(r"\b(copa.america|euro.20\d\d|euros|uefa.euro|concacaf|nations.league)\b", re.I), "soccer"),
    (re.compile(r"\bbarcelona\b", re.I), "soccer"),
    (re.compile(r"\bsoccer\b", re.I), "soccer"),

    # Horse Racing - Must be before motorsport to avoid "racing" false match
    (re.compile(r"\b(kentucky.derby|preakness|belmont.stakes|breeders.cup|triple.crown)\b", re.I), "horse_racing"),
    (re.compile(r"\b(horse.racing|thoroughbred|jockey)\b", re.I), "horse_racing"),

    # MMA
    (re.compile(r"\b(ufc|mma|bellator|pfl|one.championship)\b", re.I), "mma"),

    # Boxing
    (re.compile(r"\bboxing\b", re.I), "boxing"),

    # Motorsport / Automotive
    (re.compile(r"\b(formula.1|f1|nascar|indycar|motogp|wrc)\b", re.I), "motorsports"),
    (re.compile(r"\b(daytona.500|indy.500|le.mans|monaco.grand.prix)\b", re.I), "motorsports"),
    (re.compile(r"\b(racing|motorsport)\b", re.I), "motorsports"),
    (re.compile(r"\b(bmw|tesla|ford|gm|toyota|honda|mercedes|audi|porsche|ferrari|lamborghini|rivian|lucid)\b.*\b(release|electric|ev|model|vehicle|car)\b", re.I), "motorsports"),

    # Cricket
    (re.compile(r"\b(ipl|cricket|t20|test.match|ashes|bbl|big.bash)\b", re.I), "cricket"),

    # Rugby
    (re.compile(r"\b(rugby|six.nations|tri.nations|super.rugby|nrl)\b", re.I), "rugby"),

    # Australian Rules
    (re.compile(r"\b(afl|australian.football|aussie.rules)\b", re.I), "aussierules"),

    # Politics
    (re.compile(r"\b(election|president|congress|senate|governor|presidential|democrat|republican|trump|biden)\b", re.I), "politics"),
    (re.compile(r"\bhouse.race\b", re.I), "politics"),
    (re.compile(r"\bwhich.party.will.win\b", re.I), "politics"),
    (re.compile(r"\b(gubernatorial|midterm|primary.election|electoral.college|ballot.measure)\b", re.I), "politics"),

    # Esports
    (re.compile(r"\b(lol|league.of.legends|csgo|cs2|cs.go|dota|valorant|esports|overwatch.league)\b", re.I), "esports"),

    # Entertainment
    (re.compile(r"\b(oscar|emmy|grammy|golden.globe|academy.award|entertainer|box.office|movie|film|music|spotify|album)\b", re.I), "entertainment"),
    (re.compile(r"\b(tv.show|television|reality|bachelor|bachelorette|portnoy|youtube|tiktok|influencer)\b", re.I), "entertainment"),

    # Olympics - explicit keyword + uniquely-Olympic winter sports
    (re.compile(r"\b(olympic|olympics|paralympic)\b", re.I), "olympics"),
    # Winter sports that only appear in prediction markets during Olympics
    (re.compile(r"\bcurling\b", re.I), "olympics"),
    (re.compile(r"\bfigure.skating\b", re.I), "olympics"),
    (re.compile(r"\bspeed.skating\b", re.I), "olympics"),
    (re.compile(r"\bshort.track\b", re.I), "olympics"),
    (re.compile(r"\bfreestyle.skiing\b", re.I), "olympics"),
    (re.compile(r"\balpine.skiing\b", re.I), "olympics"),
    (re.compile(r"\bcross.country.skiing\b", re.I), "olympics"),
    (re.compile(r"\bski.jumping\b", re.I), "olympics"),
    (re.compile(r"\bski.mountaineering\b", re.I), "olympics"),
    (re.compile(r"\bnordic.combined\b", re.I), "olympics"),
    (re.compile(r"\bbiathlon\b", re.I), "olympics"),
    (re.compile(r"\bbobsled|bobsleigh\b", re.I), "olympics"),
    (re.compile(r"\b(luge|skeleton)\b", re.I), "olympics"),
    (re.compile(r"\bgold.medal\b", re.I), "olympics"),

    # Lacrosse
    (re.compile(r"\b(lacrosse|tewaaraton|pll|premier.lacrosse)\b", re.I), "lacrosse"),

    # Chess
    (re.compile(r"\bchess\b", re.I), "chess"),

    # Poker
    (re.compile(r"\b(wsop|poker|world.series.of.poker)\b", re.I), "poker"),

    # Darts. `darts` is PLURAL on purpose, and the `?` that used to be here was a
    # live mis-tag: "Dart" is the surname of NFL quarterback Jaxson Dart and tennis
    # player Harriet Dart, so `\bdarts?\b` sent "Will Jaxson Dart be the first
    # overall pick?" to darts. `_STRONG_EVIDENCE_PATTERNS` already spelled the rule
    # out; this list had not learned it. The singular loses nothing — no market
    # names the sport with one dart, and the compound forms are on the next line.
    (re.compile(r"\b(darts|pdc|bdo|premier.league.darts|world.darts|lakeside|ally.pally|world.matchplay|grand.prix.darts|world.grand.prix.darts)\b", re.I), "darts"),
    (re.compile(r"\b(nine.dart|180s|checkout|bullseye|dartboard)\b", re.I), "darts"),

    # Generic sports awards (catch-all for awards not already matched above)
    # These come after specific sport patterns so "NFL Coach" matches football first
    (re.compile(r"\bnba\s+(coach|executive|clutch|all[\s-]?star)\b", re.I), "basketball"),
    (re.compile(r"\bnfl\s+(coach|executive|comeback|walter.payton|man.of.the.year)\b", re.I), "football"),
    (re.compile(r"\bmlb\s+(manager|coach|executive|comeback)\b", re.I), "baseball"),
    (re.compile(r"\bnhl\s+(coach|jack.adams|general.manager)\b", re.I), "hockey"),
    (re.compile(r"\bmls\s+(coach|mvp|defender|goalkeeper|newcomer)\b", re.I), "soccer"),
    # "Coach of the year" / "Manager of the year" with sport context
    (re.compile(r"\b(head\s+)?coach.of.the.year\b", re.I), "football"),  # Most common in NFL context
    (re.compile(r"\bmanager.of.the.year\b", re.I), "baseball"),  # Most common in MLB context

    # Additional sports patterns commonly missed
    (re.compile(r"\b(most\s+)?wins?\s+(total|over|under)\b", re.I), "football"),  # NFL regular season wins
    (re.compile(r"\bplayoff\s+(berth|spot|appearance|contender)\b", re.I), "football"),  # Generic but usually NFL
    (re.compile(r"\bdraft\s+(pick|order|lottery|#?\d+\s+overall)\b", re.I), "football"),  # NFL/NBA draft
    (re.compile(r"\b(rushing|passing|receiving|touchdown|sack|interception)\s+(yards?|leader|record|title|king|crown)\b", re.I), "football"),
    (re.compile(r"\b(home\s+run|batting\s+average|strikeout|rbi|era\s+leader|no[\s-]?hitter|perfect\s+game)\b", re.I), "baseball"),
    (re.compile(r"\b(triple[\s-]?double|assist|rebound|block|steal)\s+(leader|record|king|title)\b", re.I), "basketball"),
    (re.compile(r"\b(shutout|hat\s+trick|gordie\s+howe|assist)\b", re.I), "hockey"),
    (re.compile(r"\b(transfer\s+window|transfer\s+fee|sign|loan)\b.*\b(epl|premier|la\s+liga|bundesliga|serie\s+a)\b", re.I), "soccer"),

    # Swimming / Track & Field / Athletics (often Olympic context)
    (re.compile(r"\b(swimming|swimmer|butterfly|backstroke|breaststroke|freestyle\s+\d+m)\b", re.I), "olympics"),
    (re.compile(r"\b(track.and.field|athletics|100m|200m|400m|800m|1500m|marathon|hurdle|javelin|shot.put|discus|pole.vault|high.jump|long.jump|decathlon|heptathlon)\b", re.I), "olympics"),

    # Crypto / Digital Assets (include common misspellings)
    (re.compile(r"\b(bitcoin|btc|ethereum|etherium|eth|solana|crypto|blockchain|defi|nft|dogecoin|doge.coin|cardano|xrp|ripple|altcoin|litecoin|polkadot|avalanche|chainlink)\b", re.I), "crypto"),
    (re.compile(r"\bprice\s+of\s+(bitcoin|btc|ethereum|etherium|eth|solana|doge|dogecoin|cardano|xrp|litecoin)\b", re.I), "crypto"),

    # Economics / Finance / Business
    (re.compile(r"\b(fed\s+rate|interest\s+rate|inflation|gdp|recession|cpi|jobs?\s+report|unemployment|treasury|tariff|federal\s+reserve|fomc|rate\s+cut|rate\s+hike|stock\s+market|s&p\s*500|nasdaq|dow\s+jones)\b", re.I), "economics"),
    (re.compile(r"\b(reserve\s+bank\s+of\s+[a-z\s]+|central\s+bank|european\s+central\s+bank|swiss\s+national\s+bank|bank\s+of\s+(?:england|japan|canada|korea|mexico|sweden|norway|israel|indonesia|thailand)|people'?s\s+bank\s+of\s+china|monetary\s+policy\s+committee|rbnz|rba|ecb|boe|boj|boc|snb|riksbank|norges\s+bank|banxico|pboc)\b.*\b(decision|rate|rates|cut|hike|hold|bps|basis\s+points?|monetary\s+policy|interest)\b", re.I), "economics"),
    (re.compile(r"\b(gas\s+price|oil\s+price|commodity|bond\s+yield|ipo|earnings)\b", re.I), "economics"),
    (re.compile(r"\b(ceo|cfo|take\s*over|acquisition|merger|board\s+of\s+directors)\b", re.I), "economics"),

    # Tech / Science / AI / Space
    (re.compile(r"\b(artificial\s+intelligence|chatgpt|openai|anthropic|deepmind|gemini\s+ai|gpt[\s-]?\d)\b", re.I), "tech"),
    (re.compile(r"\b(spacex|starship|nasa|mars\s+mission|moon\s+landing|rocket\s+launch|blue\s+origin)\b", re.I), "tech"),
    (re.compile(r"\b(self[\s-]?driving|autonomous\s+vehicle|quantum\s+computing)\b", re.I), "tech"),
    (re.compile(r"\b(satellite|space\s+station|astronaut|orbit|lunar)\b", re.I), "tech"),

    # Weather / Climate
    (re.compile(r"\b(hurricane|tornado|earthquake|wildfire|heat\s+wave|cold\s+snap|blizzard|flood)\b", re.I), "weather"),
    (re.compile(r"\b(temperature|weather|climate|el\s+ni[nñ]o|la\s+ni[nñ]a)\b", re.I), "weather"),

    # Health / Science
    (re.compile(r"\b(pandemic|covid|vaccine|fda\s+approval|bird\s+flu|mpox|virus|outbreak|drug\s+approval)\b", re.I), "health"),
    (re.compile(r"\b(cdc|who\s+declares|health\s+emergency|clinical\s+trial)\b", re.I), "health"),

    # Geopolitics / International
    (re.compile(r"\b(ukraine|russia|china|taiwan|nato|ceasefire|peace\s+deal|war|sanctions|nuclear|missile)\b", re.I), "geopolitics"),
    (re.compile(r"\b(un\s+security|united\s+nations|diplomatic|geopoliti)\b", re.I), "geopolitics"),
    (re.compile(r"\b(middle\s+east|israel|gaza|iran|north\s+korea|syria)\b", re.I), "geopolitics"),
    (re.compile(r"\b(brexit|european\s+union|eu\s+election)\b", re.I), "geopolitics"),

    # Legal / Regulatory
    #
    # `regulation` carries a negative lookahead because "REGULATION TIME" is a
    # sports term, not a legal one, and it is how Kalshi names the ninety
    # minutes / three periods before extra time: "Tj Divina vs Zilina:
    # Regulation Time Total Goals". The sports rules above are keyed on leagues
    # and famous names, so an obscure fixture matches none of them and falls to
    # here — measured 2026-09-06, 1,908 markets whose name contains "Regulation
    # Time" are filed under `legal`, against 3 markets in the whole corpus that
    # say "regulation" and mean the legal sense. This is a period qualifier
    # sitting in the court-case bucket, so a Slovak Cup goals market is off
    # every sport surface it belongs on.
    #
    # The lookahead is deliberately the narrow instrument. A market that really
    # is about regulation ("Will the EU pass the AI regulation in 2026?") still
    # lands here; only the two-word sports phrase is carved out.
    (re.compile(r"\b(supreme\s+court|scotus|indictment|verdict|trial|conviction|lawsuit|regulation(?!\s+time)|antitrust)\b", re.I), "legal"),
    (re.compile(r"\b(sec\s+charges|doj|department\s+of\s+justice|impeach|pardon)\b", re.I), "legal"),

    # Social Media / Culture
    (re.compile(r"\b(twitter|x\.com|tiktok\s+ban|social\s+media|meta\s+stock|elon\s+musk)\b", re.I), "culture"),
    (re.compile(r"\b(nobel\s+prize|pulitzer|time\s+person)\b", re.I), "culture"),

    # NASCAR numbered races (e.g., "Autotrader 400 Winner?", "Bennett 250 Winner?")
    (re.compile(r"\b(250|300|350|400|500)\s+winner\b", re.I), "motorsports"),
    (re.compile(r"\b(xfinity|craftsman|cup\s+series|talladega|bristol\s+motor|charlotte\s+motor|pocono|martinsville|sonoma|watkins\s+glen|richmond|dover|phoenix\s+raceway)\b", re.I), "motorsports"),

    # TV shows / Reality TV
    (re.compile(r"\b(love\s+is\s+blind|survivor|big\s+brother|amazing\s+race|dancing\s+with\s+the\s+stars|american\s+idol|the\s+voice|masked\s+singer|jeopardy|wheel\s+of\s+fortune|90\s+day\s+fianc|below\s+deck|real\s+housewives|the\s+traitors|squid\s+game|love\s+island|married\s+at\s+first)\b", re.I), "entertainment"),

    # Additional NFL Draft patterns
    (re.compile(r"\b(overall\s+pick|#\d+\s+pick|1st\s+pick|first\s+pick|draft\s+class)\b", re.I), "football"),

    # Economics - Powell / Fed chair
    (re.compile(r"\bpowell\b", re.I), "economics"),

    # Crypto tickers with price context
    (re.compile(r"\b(sol|ada|dot|link|avax|matic|atom|bnb|luna)\s+(price|above|below|over|under|at)\b", re.I), "crypto"),
    (re.compile(r"\bprice\s+of\s+(sol|ada|dot|link|avax|matic|atom|bnb)\b", re.I), "crypto"),

    # Engaged / relationship markets (reality TV context)
    (re.compile(r"\b(get\s+engaged|propose|engaged\s+on|wedding|married|couple)\b.*\b(show|season|episode|finale|bachelor|love)\b", re.I), "entertainment"),
    (re.compile(r"\b(show|season|episode|finale|bachelor|love)\b.*\b(get\s+engaged|propose|engaged\s+on|wedding|married|couple)\b", re.I), "entertainment"),

    # Known athletes for ambiguous markets (e.g., "US Open" disambiguation)
    # Top golfers
    (re.compile(r"\b(bryson.dechambeau|scottie.scheffler|rory.mcilroy|jon.rahm|xander.schauffele|collin.morikawa|viktor.hovland|jordan.spieth|brooks.koepka|tiger.woods|phil.mickelson|dustin.johnson|cameron.smith|hideki.matsuyama|patrick.cantlay|justin.thomas|tony.finau|max.homa|wyndham.clark|ludvig.aberg)\b", re.I), "golf"),
    # Top tennis players
    (re.compile(r"\b(novak.djokovic|carlos.alcaraz|jannik.sinner|daniil.medvedev|alexander.zverev|stefanos.tsitsipas|holger.rune|taylor.fritz|coco.gauff|iga.swiatek|aryna.sabalenka|emma.raducanu|naomi.osaka|rafael.nadal|roger.federer|serena.williams)\b", re.I), "tennis"),
]


# =============================================================================
# Game prop detection
# =============================================================================

# Pattern: "Team at/vs Team: Stat" (Kalshi game prop format)
_GAME_PROP_RE = re.compile(
    r'^(.+?)\s+(?:at|vs\.?|@)\s+(.+?):\s+(.+)$', re.IGNORECASE,
)

# Stats that uniquely identify a sport
_STAT_TO_SPORT: dict[str, str] = {
    # Basketball
    "rebounds": "basketball",
    "assists": "basketball",
    "3-pointers": "basketball",
    "three-pointers": "basketball",
    "threes": "basketball",
    "blocks": "basketball",
    "steals": "basketball",
    "turnovers": "basketball",
    "free throws": "basketball",
    "points": "basketball",
    "double-double": "basketball",
    "triple-double": "basketball",
    "dunks": "basketball",
    # Football
    "passing yards": "football",
    "rushing yards": "football",
    "receiving yards": "football",
    "touchdowns": "football",
    "interceptions": "football",
    "sacks": "football",
    "completions": "football",
    "carries": "football",
    "pass attempts": "football",
    "passing touchdowns": "football",
    "rushing touchdowns": "football",
    # Hockey
    "saves": "hockey",
    "shots on goal": "hockey",
    "power play": "hockey",
    "penalty minutes": "hockey",
    # Baseball
    "home runs": "baseball",
    "strikeouts": "baseball",
    "rbis": "baseball",
    "earned runs": "baseball",
    "walks": "baseball",
    "at-bats": "baseball",
    "innings": "baseball",
    # Queue 300D: a bare "runs" total is baseball. Kalshi's KXMLBTOTAL /
    # KXMLBTEAMTOTAL and Polymarket's "Team at Team: Total Runs O/U 8.5" carry
    # no other sport tell, so without this key the "total" fragment fell through
    # to _AMBIGUOUS_STATS → _seasonal_sport_for_college_matchup(), which returns
    # "football" in Aug–Oct. Every August MLB total-runs prop was therefore
    # mis-tagged football (and the same market flipped baseball→football at the
    # Jul 31→Aug 1 UTC boundary with no code change). Baseball totals are RUNS.
    # Keep this LAST in the baseball block so the more specific "home runs" /
    # "earned runs" keys are still reached first (they also map to baseball, so
    # this is defensive, not load-bearing — no other key in this dict contains
    # the substring "runs").
    "runs": "baseball",
    # Soccer
    "corners": "soccer",
    "shots on target": "soccer",
    "cards": "soccer",
    "fouls": "soccer",
}


def _seasonal_sport_for_college_matchup() -> Optional[str]:
    """Return None. A bare matchup with no sport signal has no sport (#1888).

    HONEST-EMPTY — Alex ruling, 2026-08-15. This function used to answer the
    question "what sport is `Team A vs Team B`?" with the current month:
    basketball Feb–Apr, baseball May–Jul, football Aug–Oct, None Nov–Jan. It
    was written for genuinely ambiguous *college* matchups, where a month
    beats a shrug. But nothing downstream restricted it to college, so it
    became the terminal fallback for **every** unmapped bare-matchup ticker on
    Kalshi, and its answer was written to ``llm_sport_category`` as persistent
    state.

    What that produced, measured in production 2026-08-15 across the
    non-ITF unmapped families (23,311 rows), is a table that is not a sport
    distribution at all — it is a calendar:

        created   basketball  baseball  football     guesser returns
        2026-02          650         3         1     basketball
        2026-03        1,935       136         2     basketball
        2026-04        2,391       157         8     basketball
        2026-05          328     1,278       146     baseball
        2026-06          142       789       285     baseball
        2026-07        3,369     6,062       878     baseball
        2026-08        1,481       916     2,354     football

    The dominant tag in every single month is exactly what this function
    returned that month. The populations underneath are soccer (Brasileirão,
    Liga MX, J-League, UECL, Allsvenskan…), cricket (ODI, Test, The Hundred),
    ice hockey (IIHF, SHL), squash, darts, table tennis, lacrosse and esports —
    not one of which is basketball, baseball or football. The specimen that
    settles it: **KXWBCGAME, the World Baseball Classic, is tagged
    ``basketball``**, because it was created in March.

    Two properties made this worse than a wrong default. The tag **migrated** —
    ``tasks/kalshi.py`` re-stamped it on every upsert, so a July row flipped
    baseball→football on its next August poll with no code change (killed
    separately, and independently, in that file). And it was **right by
    accident** often enough to look fine: KXNFL* markets created in August are
    tagged football, correctly, for entirely the wrong reason.

    So the answer is no answer. An unmapped bare matchup falls through this
    function to the rest of the cascade and lands in ``"other"``, where it
    stays until a *real* signal arrives — the ticker map growing a prefix (the
    fix that retired ITF from this population), or a name that actually names
    its sport. There is deliberately no confidence field and no college
    carve-out: a caller cannot re-derive the guess, because a guess written
    into persistent state is indistinguishable from evidence the moment it is
    read by anything that did not write it.

    The signature is kept — callers are unchanged, and the twelve-month sweep
    in ``tests/test_kalshi_itf_tennis_tagging.py`` pins the return across the
    whole clock, per gotcha #44: the defect IS the clock dependence, so the
    guard has to sweep the clock rather than stand on a convenient month.
    """
    return None


# Ambiguous stats that exist across multiple sports
_AMBIGUOUS_STATS = {
    "spread", "total points", "total", "moneyline", "money line",
    "winner", "field goals", "over/under", "spreads", "totals",
}

# Team name indicators that strongly suggest professional soccer
# (EPL, La Liga, Bundesliga, Serie A, Ligue 1, etc.)
_SOCCER_TEAM_INDICATORS = re.compile(
    r'\b('
    # Common suffixes for soccer clubs worldwide
    r'united|city|fc|rovers|wanderers|hotspur|athletic|albion|villa|palace|forest'
    r'|wolves|rangers|celtic|dynamo|sporting|olimpico'
    # EPL / EFL team names (single-word city names recognizable as soccer)
    r'|arsenal|chelsea|liverpool|everton|fulham|brentford|bournemouth'
    r'|wolverhampton|tottenham|sunderland|burnley|nottingham|brighton'
    r'|newcastle|leicester|southampton|luton|sheffield|ipswich|coventry'
    r'|middlesbrough|swansea|watford|norwich|stoke|aston|blackburn'
    # La Liga
    r'|barcelona|atletico|atlético|betis|celta|getafe|osasuna|sevilla|villarreal'
    r'|sociedad|valladolid|mallorca|girona|deportivo|vallecano|leganes|espanyol'
    # Bundesliga
    r'|bayern|dortmund|leverkusen|gladbach|frankfurt|freiburg|augsburg|mainz'
    r'|hoffenheim|wolfsburg|werder|bochum|heidenheim|darmstadt|köln|stuttgart'
    # Serie A
    r'|juventus|napoli|lazio|fiorentina|genoa|torino|empoli|sassuolo|udinese'
    r'|bologna|cagliari|verona|salernitana|frosinone|lecce|monza'
    # Ligue 1
    r'|marseille|lyon|monaco|lille|rennes|nantes|strasbourg|montpellier|brest'
    r'|reims|toulouse|lorient|clermont|metz|havre'
    # Liga MX / South America / Other
    r'|santos|palmeiras|flamengo|corinthians|boca|river|america|guadalajara|tigres'
    r')\b', re.IGNORECASE,
)


def _is_soccer_matchup(team_a: str, team_b: str) -> bool:
    """Check if team names suggest a professional soccer matchup."""
    return bool(
        _SOCCER_TEAM_INDICATORS.search(team_a)
        or _SOCCER_TEAM_INDICATORS.search(team_b)
    )


def detect_game_prop_sport(market_name: str) -> Optional[str]:
    """
    Detect sport from game prop market names like 'Boston at Golden State: Rebounds'.

    Returns the sport category if a game prop pattern is detected with a
    sport-specific stat, or None if not a game prop or stat is ambiguous.

    For ambiguous stats (spread, total points, moneyline):
    - First checks if team names indicate a soccer matchup (EPL, La Liga, etc.)
    - Then falls back to seasonal inference for college team matchups
    """
    match = _GAME_PROP_RE.match(market_name)
    if not match:
        return None

    team_a = match.group(1).strip()
    team_b = match.group(2).strip()
    stat = match.group(3).strip().lower()

    # #1230: racquet "games" stats are NOT baseball. Polymarket floods obscure
    # table-tennis (Setka / TT-Cup) player-vs-player markets like
    # "A vs. B: Total Games O/U 3.5", whose "total" fragment used to fall through
    # to the ambiguous-stat seasonal inference below → July → "baseball",
    # manufacturing the alarming "baseball 7.4% link rate" and polluting the
    # baseball cohort. Baseball totals are RUNS, never GAMES. Route "games" stats
    # to the racquet family, discriminating table-tennis (a match is best-of a few
    # games, so a small total/handicap) from tennis (a full match totals ~12-40
    # games) by the numeric threshold. table_tennis is intentionally NOT a
    # link-rate sport category, so these correctly drop out of the denominator
    # (we schedule no table-tennis events to link them to).
    racquet = _detect_racquet_game_stat(stat)
    if racquet:
        return racquet

    # Check stat against sport mapping (deterministic, sport-specific)
    for stat_keyword, sport in _STAT_TO_SPORT.items():
        if stat_keyword in stat:
            return sport

    # For ambiguous stats, check soccer teams first, then seasonal inference
    for ambiguous in _AMBIGUOUS_STATS:
        if ambiguous in stat:
            if _is_soccer_matchup(team_a, team_b):
                return "soccer"
            return _seasonal_sport_for_college_matchup()

    return None


# #1230: "games"/"game handicap" stats are racquet sports (tennis / table tennis),
# never baseball. A best-of-N table-tennis match totals a handful of games; a
# tennis match totals many more — so the threshold on the stat's number splits them.
_RACQUET_GAME_STAT_RE = re.compile(r"\b(total\s+games|games\s+o/?u|game\s+handicap|games\s+handicap)\b")
_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")
# A table-tennis match rarely exceeds ~7 games (best-of-7 → total ≤ 7, handicap
# ≤ ~4); tennis totals/handicaps run well above this. 10 is a safe split.
_TABLE_TENNIS_MAX_GAMES = 10.0


def _detect_racquet_game_stat(stat: str) -> Optional[str]:
    """Classify a "games"/"game handicap" stat as table_tennis or tennis (#1230).

    Returns ``None`` when the stat is not a games-based racquet stat, so callers
    fall through to their normal logic.
    """
    if not _RACQUET_GAME_STAT_RE.search(stat):
        return None
    nums = [abs(float(n)) for n in _NUMBER_RE.findall(stat)]
    # Small game count → table tennis; larger → tennis. No number → default to
    # table tennis, since bare "Total Games O/U" with no threshold is the Setka
    # /TT-Cup signature (real ATP/WTA game-total markets always carry a line).
    if nums and max(nums) >= _TABLE_TENNIS_MAX_GAMES:
        return "tennis"
    return "table_tennis"


# #1230 / Queue #249 Item 3: group-level table-tennis PREVENTION at ingest.
# A Setka/TT-Cup match's Polymarket parent title is a bare "Player vs. Player"
# matchup with NO sport keyword, so categorize_by_rules → detect_bare_matchup_sport
# → seasonal inference → "baseball" in summer (May–Jul). That bare-matchup path is
# the root of the recurring "baseball 7.4% link rate" mis-tag: the earlier retag
# (scripts/retag_table_tennis.py) was a repair, not a fix at the source. The
# match's CHILD props, however, carry the unambiguous "Total Games O/U N" /
# "Game Handicap" tell, which detect_game_prop_sport already splits from real
# ATP/WTA tennis by the games threshold. So classify the whole group as
# table_tennis at INGEST, protecting real MLB exactly as the retag does (any MLB
# team token or baseball-stat name in the group → not table tennis). table_tennis
# is not a link-rate sport category, so these correctly drop out of the denominator.
_MLB_TEAM_TOKEN_RE = re.compile(
    r"\b(yankees|red\s+sox|blue\s+jays|rays|orioles|guardians|twins|white\s+sox|"
    r"tigers|royals|astros|mariners|rangers|angels|athletics|braves|mets|"
    r"phillies|marlins|nationals|cubs|cardinals|brewers|reds|pirates|dodgers|"
    r"padres|giants|diamondbacks|rockies|mlb)\b",
    re.I,
)
_BASEBALL_STAT_TOKEN_RE = re.compile(
    r"\b(home\s+runs|strikeout|rbi|innings|total\s+bases|earned\s+run|"
    r"stolen\s+base|hits\s+o/?u|runs\s+o/?u)\b",
    re.I,
)


def detect_table_tennis_group(market_names: Sequence[str]) -> bool:
    """Group-level table-tennis detector for Polymarket ingest (#1230).

    ``market_names`` is one Polymarket group (a single Setka/TT-Cup match): the
    event title plus its child prop questions. Returns True when the group is a
    table-tennis match — i.e. a child prop parses to ``table_tennis`` via
    ``detect_game_prop_sport`` (small games total) — AND the group carries NO MLB
    team token or baseball-stat token (so real MLB events are never swept). The
    threshold split inside ``detect_game_prop_sport`` keeps real ATP/WTA tennis
    (large games total) out of this predicate.
    """
    names = [n for n in market_names if n]
    if not names:
        return False
    # Protect real MLB / real-baseball groups (mirror the retag's safe predicate).
    for name in names:
        if _MLB_TEAM_TOKEN_RE.search(name) or _BASEBALL_STAT_TOKEN_RE.search(name):
            return False
    return any(detect_game_prop_sport(name) == "table_tennis" for name in names)


_GAME_MATCHUP_WINNER_RE = re.compile(
    r'^(.+?)\s+(?:at|vs\.?|@)\s+(.+?)\s+(?:Winner|winner)\??$',
)


def is_game_prop(market_name: str) -> bool:
    """Check if a market name looks like a game prop or game moneyline.

    Matches both "Team vs Team: Stat" and "Team vs Team Winner?" formats.
    """
    if _GAME_PROP_RE.match(market_name) is not None:
        return True
    if _GAME_MATCHUP_WINNER_RE.match(market_name) is not None:
        return True
    return False


# Pattern: "Team at/vs Team" (bare matchup without stat, typical Kalshi format)
# Team names are typically 1-5 words, start with uppercase, and don't contain
# question marks, sentence-like structures, or common non-matchup words.
_BARE_MATCHUP_RE = re.compile(
    r'^([A-Z][\w\s.\'()]+?)\s+(?:at|vs\.?|@)\s+([A-Z][\w\s.\'()]+?)$',
)


def detect_bare_matchup_sport(market_name: str) -> Optional[str]:
    """
    Detect sport from bare matchup names like 'Iowa at Purdue'.

    Only applies seasonal inference — we can't determine the sport from
    the market name alone. Returns None during ambiguous months (Nov-Jan)
    when both football and basketball are in-season.

    Excludes sentence-like markets ("What will X say at Y?") by requiring
    the match to look like team names (starting with uppercase, no question
    marks, short enough to be team names).
    """
    # Quick filters: skip sentences, questions, and game props
    if '?' in market_name or ':' in market_name:
        return None
    if _GAME_PROP_RE.match(market_name):
        return None
    match = _BARE_MATCHUP_RE.match(market_name.strip())
    if not match:
        return None
    # Both sides should look like team names (1-5 words, under 40 chars each)
    team_a, team_b = match.group(1).strip(), match.group(2).strip()
    if len(team_a) > 40 or len(team_b) > 40:
        return None
    if len(team_a.split()) > 6 or len(team_b.split()) > 6:
        return None
    # Check if team names suggest soccer before falling back to seasonal inference
    if _is_soccer_matchup(team_a, team_b):
        return "soccer"
    return _seasonal_sport_for_college_matchup()


# =============================================================================
# Category tag generation
# =============================================================================

# Entity/topic keywords to extract as tags from market names
_TAG_KEYWORDS: list[tuple[re.Pattern, str]] = [
    # ── Politicians / public figures ──
    (re.compile(r"\btrump\b", re.I), "trump"),
    (re.compile(r"\bbiden\b", re.I), "biden"),
    (re.compile(r"\bharris\b", re.I), "harris"),
    (re.compile(r"\belon\s*musk\b", re.I), "elon_musk"),
    (re.compile(r"\bdesantis\b", re.I), "desantis"),
    (re.compile(r"\bnewsom\b", re.I), "newsom"),
    (re.compile(r"\bpowell\b", re.I), "powell"),
    (re.compile(r"\bvance\b", re.I), "vance"),
    (re.compile(r"\bobama\b", re.I), "obama"),
    (re.compile(r"\bpence\b", re.I), "pence"),
    (re.compile(r"\brfk\b|robert\s+f\.?\s+kennedy", re.I), "rfk"),
    (re.compile(r"\bhaley\b", re.I), "haley"),
    (re.compile(r"\bramaswamy\b", re.I), "ramaswamy"),
    (re.compile(r"\bbuttigieg\b", re.I), "buttigieg"),
    (re.compile(r"\bpelosi\b", re.I), "pelosi"),
    (re.compile(r"\bmcconnell\b", re.I), "mcconnell"),
    (re.compile(r"\baoc\b|ocasio.cortez\b", re.I), "aoc"),
    (re.compile(r"\bputin\b", re.I), "putin"),
    (re.compile(r"\bzelensky\b", re.I), "zelensky"),
    (re.compile(r"\bxi\s+jinping\b", re.I), "xi_jinping"),
    (re.compile(r"\bstarmer\b", re.I), "starmer"),
    (re.compile(r"\bmacron\b", re.I), "macron"),
    (re.compile(r"\btrudeau\b", re.I), "trudeau"),
    (re.compile(r"\bmodi\b", re.I), "modi"),
    # ── Political topics & institutions ──
    (re.compile(r"\belection\b", re.I), "elections"),
    (re.compile(r"\bprimary\b|primaries\b", re.I), "elections"),
    (re.compile(r"\bmidterm\b", re.I), "elections"),
    (re.compile(r"\bgovernor\b", re.I), "governors"),
    (re.compile(r"\bsupreme\s+court\b|\bscotus\b", re.I), "scotus"),
    (re.compile(r"\bcongress\b", re.I), "congress"),
    (re.compile(r"\bsenate\b", re.I), "senate"),
    (re.compile(r"\bhouse\s+of\s+rep", re.I), "house"),
    (re.compile(r"\bcabinet\b", re.I), "cabinet"),
    (re.compile(r"\bimpeach\b", re.I), "impeachment"),
    (re.compile(r"\bexecutive\s+order\b", re.I), "executive_orders"),
    (re.compile(r"\bapproval\s+rat", re.I), "approval_rating"),
    (re.compile(r"\bpardon\b", re.I), "pardons"),
    (re.compile(r"\bshutdown\b", re.I), "government_shutdown"),
    # ── Geopolitics / international ──
    (re.compile(r"\bnato\b", re.I), "nato"),
    (re.compile(r"\bukrain(?:e|ian)?\b", re.I), "ukraine"),
    (re.compile(r"\brussia\b", re.I), "russia"),
    (re.compile(r"\bchina\b", re.I), "china"),
    (re.compile(r"\btaiwan\b", re.I), "taiwan"),
    (re.compile(r"\bisrael\b", re.I), "israel"),
    (re.compile(r"\bgaza\b|palestin", re.I), "gaza"),
    (re.compile(r"\bnorth\s+korea\b", re.I), "north_korea"),
    (re.compile(r"\biran\b", re.I), "iran"),
    # ── Crypto assets ──
    (re.compile(r"\b(bitcoin|btc)\b", re.I), "bitcoin"),
    (re.compile(r"\b(ethereum|etherium|eth)\b", re.I), "ethereum"),
    (re.compile(r"\b(solana|sol\s+price)\b", re.I), "solana"),
    (re.compile(r"\b(dogecoin|doge)\b", re.I), "dogecoin"),
    (re.compile(r"\bxrp\b|ripple\b", re.I), "xrp"),
    (re.compile(r"\bcardano\b|\bada\s+price\b", re.I), "cardano"),
    (re.compile(r"\blitecoin\b|\bltc\b", re.I), "litecoin"),
    (re.compile(r"\bpolkadot\b|\bdot\s+price\b", re.I), "polkadot"),
    (re.compile(r"\bchainlink\b|\blink\s+price\b", re.I), "chainlink"),
    (re.compile(r"\bavalanche\b|\bavax\b", re.I), "avalanche"),
    (re.compile(r"\bpolygon\b|\bmatic\b", re.I), "polygon"),
    (re.compile(r"\buniswap\b|\buni\s+price\b", re.I), "uniswap"),
    (re.compile(r"\bcosmos\b|\batom\s+price\b", re.I), "cosmos"),
    (re.compile(r"\bbnb\b|binance\s+coin", re.I), "bnb"),
    (re.compile(r"\btron\b|\btrx\b", re.I), "tron"),
    (re.compile(r"\bshiba\s*inu\b|\bshib\b", re.I), "shiba_inu"),
    (re.compile(r"\btoncoin\b|\b(?:the\s+)?ton\s+price\b", re.I), "toncoin"),
    (re.compile(r"\bsui\s+price\b|\bsui\s+token\b|\bsui\s+crypto\b", re.I), "sui"),
    (re.compile(r"\baptos\b|\bapt\s+price\b", re.I), "aptos"),
    (re.compile(r"\bpepe\s+(coin|price|token|crypto)\b|\bpepe\b(?=.*\b(price|token|crypto|market)\b)", re.I), "pepe"),
    (re.compile(r"\bnear\s+protocol\b|\bnear\s+price\b", re.I), "near"),
    (re.compile(r"\barbitrum\b|\barb\s+price\b", re.I), "arbitrum"),
    (re.compile(r"\boptimism\b|\bop\s+price\b", re.I), "optimism"),
    (re.compile(r"\bcelestia\b|\btia\s+price\b", re.I), "celestia"),
    (re.compile(r"\bjupiter\b|\bjup\s+price\b", re.I), "jupiter"),
    (re.compile(r"\brender\b|\brndr\b", re.I), "render"),
    (re.compile(r"\bstacks\b|\bstx\b", re.I), "stacks"),
    (re.compile(r"\bworldcoin\b|\bwld\b", re.I), "worldcoin"),
    # ── Crypto topics ──
    (re.compile(r"\bcrypto\s+etf\b|\bbitcoin\s+etf\b|\bethereum\s+etf\b|\betf\b(?=.*\bcrypto\b)", re.I), "crypto_etf"),
    (re.compile(r"\bdefi\b", re.I), "defi"),
    (re.compile(r"\bnft\b", re.I), "nft"),
    (re.compile(r"\bstablecoin\b", re.I), "stablecoin"),
    (re.compile(r"\bmeme\s*coin\b", re.I), "meme_coin"),
    (re.compile(r"\bhalving\b", re.I), "halving"),
    (re.compile(r"\bcrypto\s+market\s+cap\b|\btotal\s+crypto\b", re.I), "crypto_market_cap"),
    # ── Economics / finance ──
    (re.compile(r"\bfed\s+(rate|fund|cut|hike|meeting|decision)\b|\bfederal\s+reserve\b|\bfomc\b", re.I), "fed"),
    (re.compile(r"\binflation\b|\bcpi\b", re.I), "inflation"),
    (re.compile(r"\bgdp\b", re.I), "gdp"),
    (re.compile(r"\brecession\b", re.I), "recession"),
    (re.compile(r"\bunemployment\b|\bjobs?\s+report\b|\bnonfarm\b", re.I), "unemployment"),
    (re.compile(r"\btariff\b", re.I), "tariffs"),
    (re.compile(r"\bdebt\s+ceiling\b", re.I), "debt_ceiling"),
    (re.compile(r"\bs&p\s*500\b|\bsp500\b|\bspx\b", re.I), "sp500"),
    (re.compile(r"\bnasdaq\b", re.I), "nasdaq"),
    (re.compile(r"\bdow\s+jones\b|\bdjia\b", re.I), "dow"),
    (re.compile(r"\btreasury\b|\byield\b", re.I), "treasury"),
    (re.compile(r"\boil\s+price\b|\bcrude\s+oil\b|\bwti\b|\bbrent\b", re.I), "oil"),
    (re.compile(r"\bgold\s+price\b", re.I), "gold"),
    # ── Weather / climate ──
    (re.compile(r"\bhurricane\b|\btropical\s+storm\b", re.I), "hurricanes"),
    (re.compile(r"\btornado\b", re.I), "tornadoes"),
    (re.compile(r"\bwildfire\b", re.I), "wildfires"),
    (re.compile(r"\bearthquake\b", re.I), "earthquakes"),
    (re.compile(r"\btemperature\b|\bdegrees?\b.*\b(high|record|above|below)\b", re.I), "temperature"),
    (re.compile(r"\bsnowfall\b|\bblizzard\b", re.I), "snowfall"),
    (re.compile(r"\brainfall\b|\bflooding\b", re.I), "rainfall"),
    # ── Entertainment / culture ──
    (re.compile(r"\blove\s+is\s+blind\b", re.I), "love_is_blind"),
    (re.compile(r"\boscar\b", re.I), "oscars"),
    (re.compile(r"\bgrammy\b", re.I), "grammys"),
    (re.compile(r"\bemmy\b", re.I), "emmys"),
    (re.compile(r"\btony\s+award\b", re.I), "tonys"),
    (re.compile(r"\bgolden\s+globe\b", re.I), "golden_globes"),
    (re.compile(r"\bnobel\b", re.I), "nobel"),
    (re.compile(r"\bbillboard\b", re.I), "billboard"),
    (re.compile(r"\bbox\s+office\b", re.I), "box_office"),
    (re.compile(r"\bsurvivor\b", re.I), "survivor"),
    (re.compile(r"\bbachelor\b", re.I), "bachelor"),
    (re.compile(r"\breal\s+housewives\b", re.I), "real_housewives"),
    (re.compile(r"\bsnl\b|saturday\s+night\s+live", re.I), "snl"),
    (re.compile(r"\bjeopardy\b", re.I), "jeopardy"),
    (re.compile(r"\bwheel\s+of\s+fortune\b", re.I), "wheel_of_fortune"),
    # ── Companies / tech ──
    (re.compile(r"\btesla\b", re.I), "tesla"),
    (re.compile(r"\bspacex\b", re.I), "spacex"),
    (re.compile(r"\bopenai\b", re.I), "openai"),
    (re.compile(r"\bgoogle\b|\balphabet\b", re.I), "google"),
    (re.compile(r"\bapple\b(?=.*\b(stock|price|market|cap|revenue|iphone)\b)", re.I), "apple"),
    (re.compile(r"\bmeta\b(?=.*\b(stock|price|market|zuckerberg)\b)", re.I), "meta"),
    (re.compile(r"\bnvidia\b|\bnvda\b", re.I), "nvidia"),
    (re.compile(r"\bmicrosoft\b|\bmsft\b", re.I), "microsoft"),
    (re.compile(r"\bamazon\b|\bamzn\b", re.I), "amazon"),
    (re.compile(r"\btiktok\b", re.I), "tiktok"),
    # ── AI / technology topics ──
    (re.compile(r"\bai\s+model\b|\bllm\b|\bchatgpt\b|\bgpt[- ]?\d\b", re.I), "ai"),
    (re.compile(r"\bagi\b", re.I), "agi"),
    (re.compile(r"\bartificial\s+general\s+intelligence\b", re.I), "agi"),
    (re.compile(r"\bself[- ]driving\b|\bautonomous\s+vehicle\b", re.I), "self_driving"),
    # ── Major sports events ──
    (re.compile(r"\bsuper\s+bowl\b", re.I), "super_bowl"),
    (re.compile(r"\bworld\s+series\b", re.I), "world_series"),
    (re.compile(r"\bmarch\s+madness\b", re.I), "march_madness"),
    (re.compile(r"\bstanley\s+cup\b", re.I), "stanley_cup"),
    (re.compile(r"\bnba\s+finals\b", re.I), "nba_finals"),
    (re.compile(r"\bolympic\b", re.I), "olympics"),
    # ── Market types ──
    (re.compile(r"\bmvp\b", re.I), "mvp"),
    (re.compile(r"\brookie\s+of\s+the\s+year\b", re.I), "rookie_of_year"),
    (re.compile(r"\bcoach\s+of\s+the\s+year\b", re.I), "coach_of_year"),
]

# Non-sport categories for cross-referencing
_CROSS_CATEGORY_KEYWORDS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(bitcoin|btc|ethereum|etherium|crypto|blockchain|solana|dogecoin|cardano|litecoin|polkadot|chainlink|avalanche|polygon|defi|nft|stablecoin)\b", re.I), "crypto"),
    (re.compile(r"\b(trump|biden|harris|election|congress|senate|president|governor|scotus|supreme\s+court|impeach|vance|pelosi|desantis|newsom)\b", re.I), "politics"),
    (re.compile(r"\b(fed\s+rate|inflation|gdp|recession|tariff|interest\s+rate)\b", re.I), "economics"),
    (re.compile(r"\b(ai|artificial\s+intelligence|chatgpt|openai|spacex)\b", re.I), "tech"),
]


def generate_category_tags(
    market_name: str,
    llm_sport_category: Optional[str] = None,
    llm_league: Optional[str] = None,
    category: Optional[str] = None,
) -> list[str]:
    """
    Generate tags for multi-category support.

    Tags enable markets to appear in multiple categories (e.g., a market
    about Trump's Bitcoin policy gets tags for both "politics" and "crypto").

    Args:
        market_name: The market name
        llm_sport_category: Primary category
        llm_league: League abbreviation
        category: Market type (championship, mvp, etc.)

    Returns:
        Sorted list of unique tags
    """
    tags: set[str] = set()

    # Add primary category
    if llm_sport_category and llm_sport_category != "other":
        tags.add(llm_sport_category)

    # Add league as tag
    if llm_league:
        tags.add(llm_league.lower())

    # Add market type
    if category and category not in ("other", "championship"):
        tags.add(category)

    # Extract entity/topic tags from market name
    for pattern, tag in _TAG_KEYWORDS:
        if pattern.search(market_name):
            tags.add(tag)

    # Detect cross-category relevance
    # (e.g., a sports market mentioning crypto should also get "crypto" tag)
    for pattern, cross_cat in _CROSS_CATEGORY_KEYWORDS:
        if pattern.search(market_name):
            tags.add(cross_cat)

    # Mark game props
    if is_game_prop(market_name):
        tags.add("game_prop")

    return sorted(tags)


_POLITICAL_FIGURE_RE = re.compile(
    r"\b(trump|biden|harris|obama|vance|president|presidential|"
    r"vice\s+president|potus|first\s+lady|white\s+house)\b",
    re.I,
)

# Civic / personal actions that are NEVER sports markets, even when the name
# coincidentally contains a sport keyword (a venue like "golf club" or an
# athlete's name like "Tiger Woods"). Used to stop a political figure's
# activity from being filed under golf/tennis/etc.
#   - "How many times will Trump visit Trump National Golf Club" → politics
#   - "Will Trump pardon Tiger Woods" → politics
_NON_SPORT_ACTION_RE = re.compile(
    r"\b(pardon|impeach|indict|inaugurat|deport|nominat|appoint|fire[ds]?|"
    r"resign|sanction|tariff|veto|sign(?:\s+into\s+law)?|"
    r"visit|tour|rally|campaign|fundrais)\w*\b",
    re.I,
)


# ============================================================================
# Misfiled SUBJECT — when the venue's own tag names the wrong non-sport shelf
# ============================================================================
#
# `_non_sport_override` above fixes "a sport keyword appears but this is not a
# sport". This fixes the other half: the venue tagged the market with a real,
# non-sport category, and that category is not what the market is about.
#
# THE MEASUREMENT (CAL-P132, re-measured 2026-08-29). 104 Polymarket markets carry
# `llm_sport_category = 'tech'` while being nothing of the kind:
#
#     71  epidemiology     "Flu Hospitalization Rate Week 32, 2026?"
#                          "Measles cases in U.S. by February 28?"
#     26  seismic/volcanic "10.0 or above earthquake before 2027?"
#      7  weather hazard   "How many acres will Palisades wildfire burn by Friday?"
#                          "How many Tornadoes in the US in June?"
#
# It is not the tag map's fault and cannot be fixed there: Polymarket tags
# "Flu Hospitalization Rate Week 10" with the single tag `tech`, and the earthquake
# markets with `['earthquakes', 'tech']`. There is no tag to remap. The title is the
# only place the subject is actually written down.
#
# ONLY THE UNAMBIGUOUS TWO SHIP. Epidemiology has a `health` shelf and weather
# hazards have a `weather` shelf, both already populated by the tag map. The 26
# seismic and volcanic markets do NOT have a right shelf — an earthquake is not
# weather — and routing them to `other` would be a no-op anyway, because the
# Polymarket writer only updates `llm_sport_category` when the new value is not
# "other". They are left where they are and raised as a taxonomy question rather
# than moved somewhere else that is also wrong.
#
# `hantavirus` added 2026-09-09 (#4264): "Hantavirus pandemic in 2026?" held page-one
# slot 5 under a 🌤 WEATHER chip. `pandemic` already caught that one, but its sibling
# "Hantavirus vaccine in 2026?" named no other disease word and was the single row the
# weather-shelf census could not reach. `vaccine` was measured as the alternative and
# NOT added: across the tech, other and weather shelves it matched exactly one open
# market — that same hantavirus row — so it buys nothing `hantavirus` does not, while
# widening the pattern into vaccine-policy titles nobody has censused.
_EPIDEMIOLOGY_RE = re.compile(
    r"\b(?:measles|influenza|\bflu\b|h5n1|bird\s+flu|covid|coronavirus|"
    r"polio|ebola|mpox|monkeypox|cholera|dengue|malaria|hantavirus|"
    r"outbreak|epidemic|pandemic|hospitalization\s+rate|"
    r"cdc\b|who\s+declares?)\b",
    re.I,
)

# The CLIMATE-RECORD arm (#7914) is the second alternation below, and it is
# scoped by a noun rather than left to the superlative alone.
#
# The hazard words above are all events — a hurricane, a wildfire, a drought.
# A climate market often names no hazard at all: "Will summer 2026 be France's
# hottest summer on record?" is a weather question whose only tell is a
# superlative and a period. Measured 2026-09-22 on the two shelves this override
# is allowed to correct, the bare superlatives `hottest|warmest|coldest|
# wettest|driest|snowiest` match exactly THREE open markets and all three are
# genuine climate questions wearing the wrong chip:
#
#     tech   September 2026 1st, 2nd, or 3rd hottest on record?
#     tech   Where will 2026 rank among the hottest years on record?
#     tech   Will summer 2026 be France's hottest summer on record?   (via #7914)
#
# THE NOUN IS REQUIRED ANYWAY, because that census is present-absence evidence
# and not a class guard — the CERT-540 lesson. A superlative on its own is a
# common English intensifier ("the hottest new AI startup", "the hottest stock",
# "hottest toy of the holiday season") and every one of those would land on the
# weather shelf. Requiring `on record` or a period noun within one word makes
# the pattern say "a temperature extreme over a span of time", which is what a
# climate-record market is and what an intensifier never is.
#
# The gap is DELIBERATELY ONE WORD, not two. At two, "Hottest album of summer?"
# matches — the intervening "album of" is exactly the shape that makes the
# superlative figurative. `test_the_climate_arm_refuses_a_figurative_superlative`
# holds the bound.
_WEATHER_HAZARD_RE = re.compile(
    r"\b(?:hurricane|tropical\s+storm|named\s+storm|tornado(?:es)?|"
    r"wildfire|blizzard|heat\s+wave|heatwave|"
    r"snowfall|rainfall|drought)\b"
    r"|"
    r"\b(?:hottest|warmest|coldest|wettest|driest|snowiest)\s+"
    r"(?:\w+\s+){0,1}?"
    r"(?:on\s+record|years?|summers?|winters?|springs?|autumns?|falls?"
    r"|months?|days?|seasons?)\b",
    re.I,
)

# A WORD-BINGO market is about who says a word, not about the word's subject.
# "Will Trump say 'Flu' this week?" is politics; "Will Leavitt say 'CDC' or 'WHO'
# during the next White House Press Briefing?" is politics. Both were moved to
# `health` by the first cut of this rule, measured on production, which is what put
# this guard here. Alex's D19 covers what to do with the 867 of these on Polymarket;
# this only refuses to re-shelve them.
_WORD_BINGO_RE = re.compile(
    r"\b(?:say|says|said|mention|mentions|mentioned|utter|utters)\b",
    re.I,
)

#: Shelves this override is allowed to correct, and NO MORE.
#:
#: Kept to the two that the CAL-P132 measurement actually named. A wider set was
#: built and measured first: adding `politics` and `geopolitics` moved ten more open
#: markets, of which two were plainly wrong ("Will Trump say 'Fever' or 'Flu' this
#: week?") and the rest were a product question about where a tropical-storm-landfall
#: market belongs, not a defect. Re-shelving politics is somebody's decision, not a
#: side effect of fixing tech.
#:
#: A market already filed under `health` is left alone — re-deciding a correct answer
#: is how two classifiers start disagreeing — and a SPORT category is never touched
#: here, because the caller's sport-promotion arms run first and win.
_SUBJECT_OVERRIDE_SOURCES = frozenset({"tech", "other"})

#: The EPIDEMIOLOGY arm may also correct the `weather` shelf. #4264, measured
#: 2026-09-09 on production: 22 open Polymarket markets sit on `weather` while their
#: titles say ebola (18), flu hospitalization rate (4 counted here via the shared
#: pattern), pandemic, measles or hantavirus. One of them — "Hantavirus pandemic in
#: 2026?" — held page-one slot 5 wearing a 🌤 WEATHER chip.
#:
#: The clause above still holds; what it assumed does not. "Re-deciding a correct
#: answer" presumes `weather` IS a correct answer, and for a hantavirus pandemic it
#: is not. CAL-P132 censused the `tech` shelf and scoped its fix to what it had
#: measured; the `weather` shelf was never censused. These are the same defect one
#: shelf over.
#:
#: Only the epidemiology arm widens. `_WEATHER_HAZARD_RE` still cannot fire on a row
#: already filed `weather`, so this override can still never re-decide a market into
#: the shelf it is already on, and the stated epidemiology-beats-weather ordering is
#: what makes the widened arm safe: a title has to name a disease to move.
#:
#: The control that bounds it, re-run every ship: the 982 open weather-shelf markets
#: whose titles name earthquakes, volcanoes, sea ice, El Niño, ski resorts or a white
#: Christmas must STAY weather. A blanket "the weather shelf is suspect" sweep is a
#: bigger regression than the bug.
_EPIDEMIOLOGY_OVERRIDE_SOURCES = _SUBJECT_OVERRIDE_SOURCES | {"weather"}


def misfiled_subject(market_name: str, current_category: Optional[str]) -> Optional[str]:
    """The shelf this market's TITLE says it belongs on, or None to leave it alone.

    Returns `"health"` or `"weather"` only, and only when the title says so
    unambiguously and the market is currently on one of the shelves this override is
    allowed to correct. Everything else returns None, so the function can only move a
    market between two named destinations and never invents a third.

    Deliberately conservative in both directions:

    * It never fires on a market already filed under `health` — there is nothing to
      correct, and re-deciding a correct answer is how two classifiers start
      disagreeing.
    * It never returns `"weather"` for a market already filed `weather`, so it can
      still never re-decide a market into the shelf it is already on.
    * It never fires on a sport category. A "Flu Game" basketball market stays
      basketball, because the caller only consults this after its sport-promotion
      arms have had their turn.
    * It never fires on a word-bingo market, whose subject is the speaker.
    * Epidemiology beats weather when a title somehow contains both, because a
      disease outbreak during a hurricane is a health market. Stated rather than
      left to pattern order — and since #4264 this ordering is load-bearing rather
      than defensive: the epidemiology arm is the one allowed to correct `weather`,
      so a title has to name a disease to leave that shelf.
    """
    if not market_name:
        return None
    current = current_category or "other"
    if current not in _EPIDEMIOLOGY_OVERRIDE_SOURCES:
        return None
    if _WORD_BINGO_RE.search(market_name):
        return None
    if _EPIDEMIOLOGY_RE.search(market_name):
        return "health"
    if current in _SUBJECT_OVERRIDE_SOURCES and _WEATHER_HAZARD_RE.search(market_name):
        return "weather"
    return None


_CENTRAL_BANK_RE = re.compile(
    r"\b(?:reserve\s+bank\s+of\s+(?:new\s+zealand|australia|india)|"
    r"bank\s+of\s+(?:england|japan|canada|korea|mexico|sweden|norway|israel|indonesia|thailand)|"
    r"european\s+central\s+bank|swiss\s+national\s+bank|people'?s\s+bank\s+of\s+china|"
    r"federal\s+reserve|monetary\s+policy\s+committee|central\s+bank|"
    r"fomc|ecb|rbnz|rba|boe|boj|boc|snb|riksbank|norges\s+bank|banxico|pboc)\b",
    re.I,
)
_RATE_ACTION_CONTEXT_RE = re.compile(
    r"\b(?:decision|interest\s+rate|policy\s+rate|cash\s+rate|bank\s+rate|base\s+rate|"
    r"rate\s+(?:decision|cut|hike|increase|decrease|hold)|cut|hike|hold|bps|basis\s+points?|"
    r"monetary\s+policy)\b",
    re.I,
)
_EXPLICIT_RATE_DECISION_RE = re.compile(
    r"\b(?:interest\s+rate\s+decision|policy\s+rate\s+decision|cash\s+rate\s+decision|"
    r"fed\s+rate\s+decision|fed\s+interest\s+rate|fomc\s+decision)\b",
    re.I,
)
_CB_LEADERSHIP_RE = re.compile(
    r"\b(?:nominate|nominee|confirm|confirmation|chair|chairman|chairwoman|"
    r"governor|appoint|fire|resign|impeach)\b",
    re.I,
)
_RATE_DECISION_OVERRIDE_SOURCES = frozenset({"politics", "geopolitics", "other"})


def is_rate_decision_market(market_name: str) -> bool:
    """Return True for central-bank monetary policy / interest-rate decision markets (#14561)."""
    if not market_name:
        return False
    if _CB_LEADERSHIP_RE.search(market_name):
        return False
    if _EXPLICIT_RATE_DECISION_RE.search(market_name):
        return True
    return bool(
        _CENTRAL_BANK_RE.search(market_name)
        and _RATE_ACTION_CONTEXT_RE.search(market_name)
    )


def correct_rate_decision_category(
    market_name: str, current_category: Optional[str]
) -> Optional[str]:
    """Re-file a central-bank rate decision tagged politics/geopolitics/other as economics (#14561)."""
    if not market_name:
        return current_category
    normalized = (current_category or "other").strip().lower()
    if normalized in _RATE_DECISION_OVERRIDE_SOURCES and is_rate_decision_market(
        market_name
    ):
        return "economics"
    return current_category


# "Pirates" is also the Pittsburgh club, so sea-piracy wording has to say which
# one is meant (#13090: "Will Somali pirates successfully seize a vessel").
_SEA_PIRACY_RE = re.compile(
    r"(?=.*\bpirates?\b).*\b(somali|somalia|vessels?|hijack\w*|tankers?|"
    r"cargo\s+ships?|gulf\s+of\s+aden|red\s+sea)\b",
    re.I,
)


def _non_sport_override(market_name: str) -> Optional[str]:
    """Detect markets about a political figure's civic action that only mention a
    sport keyword incidentally (venue name, pardoned athlete, etc.).

    Returns "politics" when a head-of-state name co-occurs with a clearly
    non-sport action verb; otherwise None. This guards against false golf/tennis
    classification from venue names ("Trump National Golf Club") or athlete
    names ("pardon Tiger Woods"). It deliberately does NOT fire on real sports
    markets (no political figure + civic action pairing there).
    """
    if not market_name:
        return None
    if _POLITICAL_FIGURE_RE.search(market_name) and _NON_SPORT_ACTION_RE.search(
        market_name
    ):
        return "politics"
    if _SEA_PIRACY_RE.search(market_name):
        return "geopolitics"
    return None


# --- Positive-evidence scoring (F3, queue 402) -------------------------------
#
# SPORT_PATTERNS used to be consumed first-match-wins. That made the ORDER of the
# list the classifier, so one ambiguous English word decided the sport and the
# rest of the title was never read: "New Zealand Darts **Masters**" -> golf,
# "**World Series** of Darts" -> baseball, "Practical **Magic** 2 - Rotten
# Tomatoes score" -> basketball. The wrong value is then persisted into
# `llm_sport_category`, which is the first term of the canonical market key, so
# a single mis-read word contaminates the key, the feed and every league page
# (queue 401 census: ~49 live specimens).
#
# The fix is to score ALL matches instead of taking the first, weighting each by
# how much the matched TEXT actually commits to that category:
#
#   ambiguous match  -> 1   "Masters", "World Cup", "Magic" -- real words that
#                           name the sport only some of the time
#   ordinary match   -> 3   "PGA", "NL Manager", "WTA"
#   strong match     -> 5   "Rotten Tomatoes", "PDC", "Darts" -- these commit
#
# A lone ambiguous match still wins if nothing competes, which is what keeps
# "Masters Tournament Winner" -> golf. It loses the moment a competitor has real
# evidence, which is what moves "New Zealand Darts Masters" -> darts. Ties fall
# back to SPORT_PATTERNS order, so undisputed behaviour is unchanged.

_AMBIGUOUS_WEIGHT = 1
_DEFAULT_WEIGHT = 3
_STRONG_WEIGHT = 5

# The ambiguity VOCABULARY: matched text that is a common English word or a name
# shared across domains. Keyed on the text the pattern actually matched,
# normalized, NOT on the pattern -- most of these live inside big team-name
# alternations where their siblings ("celtics", "yankees") are unambiguous.
#
# This set says only WHICH WORDS are ordinary. Which CATEGORY each one is
# ambiguous *for* is derived from the patterns themselves, in `_AMBIGUOUS_FOR`
# below -- so a team name added to an alternation inherits its ambiguity with no
# second edit here, and an entry naming a word no pattern matches cannot rot
# unnoticed. (Three already had: "jazz", "kings" and "browns" appear in no
# pattern in this file, so they have never weighted anything.)
_AMBIGUOUS_EVIDENCE = frozenset({
    # Tournament words shared by golf / darts / snooker / esports / tennis.
    "masters", "the open", "open",
    # Shared by baseball / darts / poker ("World Series of ...").
    "world series",
    # Shared by soccer / chess / cricket / rugby ("... World Cup").
    "world cup",
    # Shared by soccer and darts ("Premier League Darts").
    "premier league",
    # NBA/NHL team names that are ordinary nouns.
    "magic", "thunder", "heat", "jazz", "nets", "kings", "wizards", "suns",
    "bucks", "hawks", "lightning", "avalanche", "rockets", "blazers",
    # MLB/NFL team names that are ordinary nouns.
    "giants", "angels", "athletics", "rays", "marlins", "chargers", "bills",
    "saints", "bears", "titans", "eagles", "cardinals", "browns",
    # NHL team name that is also the upper chamber of the US Congress (#4229).
    "senators",
    # NHL team name that is also a crypto exchange (#6955). Measured over every
    # row in the corpus whose title says "kraken": 26 of 27 are Seattle hockey
    # and every one of them carries a second hockey token ("vs. Canucks", "SEA
    # Kraken at DAL Stars"), so demoting the noun costs them nothing; the 27th is
    # "Kraken IPO by ___ ?", which tied 3-3 with `economics` and lost on
    # SPORT_PATTERNS order alone.
    "kraken",
})

# Evidence that genuinely commits to a domain. These run IN ADDITION to
# SPORT_PATTERNS and exist because the ambiguous token above would otherwise win
# unopposed. Note `\bdarts\b` is PLURAL on purpose: "Dart" is the surname of an
# NFL quarterback (Jaxson Dart) and a tennis player (Harriet Dart), and matching
# it would trade one mis-tag class for another.
_STRONG_EVIDENCE_PATTERNS = [
    (re.compile(r"\bdarts\b|\b(pdc|world\s+matchplay|ally\s+pally|nine[\s-]?dart)\b", re.I), "darts"),
    (re.compile(r"\b(rotten\s+tomatoes|tomatometer|box\s+office|opening\s+weekend)\b", re.I), "entertainment"),
    (re.compile(r"\b(valorant|most\s+kills|single\s+map|esports)\b", re.I), "esports"),
    (re.compile(r"\b(mayoral|next\s+governor|ballot\s+measure)\b", re.I), "politics"),
    # "Senators" is the Ottawa (NHL) and Belleville (AHL) clubs AND the upper
    # chamber of the US Congress (#4229 — 17 rows, incl. a "Fed Chair" card
    # badged HOCKEY on production). Weakening the noun alone is not enough:
    # "Which Senators will vote for Kari Lake?" carries no other evidence, so a
    # 1-point hockey match would still win unopposed. What commits is the
    # legislative CONSTRUCTION, not the noun — a hockey team does not vote on a
    # nominee, get confirmed, or lose a re-election. Keyed as senate/senator
    # CO-OCCURRING with a legislative act, in either order, so that
    # "Senators vs. Maple Leafs" and "OTT Senators at TOR Maple Leafs: Points"
    # match nothing here and stay hockey. Same shape as the `\bdarts\b` rule
    # above: name the phrase that commits, never the ambiguous token.
    (re.compile(
        r"\b(?:senate|senators?)\b(?=.{0,90}?\b(?:vote[sd]?|voting|confirm\w*|"
        r"re-?election|reelect\w*|impeach\w*|convict\w*|nominee|nomination|"
        r"filibuster|cloture|caucus|incumbent)\b)"
        r"|\b(?:vote[sd]?|voting|confirm\w*|re-?election|reelect\w*|impeach\w*|"
        r"convict\w*|nominee|nomination|filibuster|cloture)\b"
        r"(?=.{0,90}?\b(?:senate|senators?)\b)", re.I), "politics"),
    # "Hurricanes" is the Carolina (NHL) club AND the storm (#6955 — 17 open rows
    # badged HOCKEY on production, incl. the four "Will there be N hurricanes
    # during the Atlantic Hurricane Season in 2026?" questions a reader meets on
    # /search today). Same shape as the `senators` rule above, and for the same
    # reason: what commits is the meteorological CONSTRUCTION, not the noun.
    #
    # Weakening the noun was measured and is NOT enough. The weather entry in
    # SPORT_PATTERNS is singular-only (`\bhurricane\b` does not match the plural),
    # so "How many Atlantic hurricanes will there be in 2026?" scores hockey 3
    # against NOTHING — and a lone ambiguous match still wins unopposed by design.
    # Demoting the token would have left that row, and the two "make landfall"
    # rows, exactly where they were while silently weakening every real Hurricanes
    # fixture.
    #
    # So this names storm seasons, named storms, landfall, storm surge, the
    # Saffir-Simpson scale, and hurricanes qualified by an OCEAN BASIN. Note the
    # basin list carries no US state: "Carolina Hurricanes" is the club, and
    # putting `carolina` here — which the first cut of this rule did — hands the
    # weather shelf a hockey team.
    (re.compile(
        r"\b(?:hurricane|tropical\s+storm|typhoon|cyclone|storm)\s+season\b"
        r"|\bnamed\s+storms?\b"
        r"|\blandfall\b|\bstorm\s+surge\b|\bsaffir[\s-]?simpson\b"
        r"|\b(?:atlantic|pacific|caribbean|gulf)\s+(?:hurricanes|storms)\b"
        r"|\bcategory\s+[1-5]\s+(?:hurricane|storm)\b", re.I), "weather"),
    (re.compile(r"\bchess\b", re.I), "chess"),
    (re.compile(r"\bsnooker\b", re.I), "snooker"),
    # Track and field. Deliberately does NOT match bare "athletics": that word is
    # the Oakland A's far more often than it is the sport, and claiming it would
    # trade this mis-tag class for a worse one. Only phrases that commit, plus
    # field events whose names are not English words in any other domain. Note
    # what is ALSO absent: bare race distances ("100m"). "$100M" is a live
    # entertainment box-office market shape, so `\b100\s?m\b` would veto real
    # rows -- the same "one ambiguous token decides" bug this file exists to fix.
    (re.compile(
        r"\b(world\s+athletics|track\s+and\s+field|diamond\s+league|"
        r"heptathlon|decathlon|steeplechase|pole\s+vault|shot\s+put|"
        r"javelin|triple\s+jump)\b", re.I), "athletics"),
]

# Domains we can RECOGNISE but have no category for. Matching one is a veto: it
# proves the market is not the sport an ambiguous token suggested, without
# claiming to know what it is. Returning None hands the row to the LLM fallback,
# which is strictly better than persisting a confident wrong answer -- a wrong
# sport corrupts the canonical key, a missing one just leaves it to the next
# stage. (Directive 2026-08-24: "positive-evidence scoring plus the non-sport
# veto".)
_VETO_ONLY_CATEGORIES = frozenset({"snooker", "athletics"})


# (category, normalized_text) pairs -- DERIVED, never restated. Ambiguity is a
# relation between a word and a claimant, not a property of the word: the flat
# set said "athletics is weak" and so weakened it for every category at once,
# which is why "World Athletics Championship 100m Winner" came out BASEBALL --
# the Oakland A's token scored 1, nothing outscored 1, and a lone ambiguous match
# wins unopposed. Pairing it means a word is only discounted for the category
# whose claim on it is actually doubtful.
def _normalize_evidence(matched_text: str) -> str:
    """Fold matched text to the key both the ambiguity table and the dedup use."""
    return re.sub(r"[^a-z0-9]+", " ", matched_text.lower()).strip()


def _derive_ambiguous_pairs() -> frozenset[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for pattern, category in (*SPORT_PATTERNS, *_STRONG_EVIDENCE_PATTERNS):
        for token in _AMBIGUOUS_EVIDENCE:
            match = pattern.search(token)
            if match and _normalize_evidence(match.group(0)) == token:
                pairs.add((category, token))
    return frozenset(pairs)


_AMBIGUOUS_FOR = _derive_ambiguous_pairs()


def _evidence_weight(matched_text: str, category: str) -> int:
    """Weight a single pattern hit by how much its matched TEXT commits FOR THIS
    CATEGORY.

    Ambiguity is a relation between a word and a claimant, not a property of the
    word. The flat set could only say "athletics is a weak word" -- so it also
    weakened the categories for which that word is decisive. `_AMBIGUOUS_FOR`
    keys on ``(category, text)``: "athletics" is ambiguous when BASEBALL claims it
    (the Oakland A's) and unremarkable elsewhere; "open" is ambiguous for golf and
    tennis and means nothing to hockey.
    """
    normalized = _normalize_evidence(matched_text)
    if (category, normalized) in _AMBIGUOUS_FOR:
        return _AMBIGUOUS_WEIGHT
    return _DEFAULT_WEIGHT


def score_sport_evidence(search_text: str) -> dict[str, int]:
    """Total the evidence for every category present in ``search_text``.

    Exposed (not underscore-private) because the C1 regression corpus and any
    future audit need to see the breakdown, not just the verdict.
    """
    # Count DISTINCT evidence, not regex hits. `pattern.search()` stopped at the
    # first hit, so a category scored once per PATTERN it happened to be split
    # across -- which measures how the regexes were authored, not how much the
    # text commits. Measured on the live lists: football owns 20 patterns and
    # cricket owns 1, so "rajasthan royals to win ipl t20" scored cricket 3 (its
    # three cricket terms all live in one alternation) against baseball 3 (the
    # single incidental token "royals"), and the tie-break handed a cricket
    # market to baseball. Deduping on the matched TEXT keeps the other direction
    # honest too: one word matched by five of a category's patterns is still one
    # piece of evidence, so a category cannot farm its own alternation count.
    seen: dict[str, set[str]] = {}
    scores: dict[str, int] = {}

    def _credit(category: str, matched_text: str, weight: int) -> None:
        normalized = _normalize_evidence(matched_text)
        if normalized in seen.setdefault(category, set()):
            return
        seen[category].add(normalized)
        scores[category] = scores.get(category, 0) + weight

    for pattern, category in SPORT_PATTERNS:
        for match in pattern.finditer(search_text):
            text = match.group(0)
            _credit(category, text, _evidence_weight(text, category))
    for pattern, category in _STRONG_EVIDENCE_PATTERNS:
        for match in pattern.finditer(search_text):
            _credit(category, match.group(0), _STRONG_WEIGHT)
    return scores


def _best_category(search_text: str) -> Optional[str]:
    """Pick the highest-scoring category, breaking ties by SPORT_PATTERNS order."""
    scores = score_sport_evidence(search_text)
    if not scores:
        return None

    # Tie-break by first appearance in SPORT_PATTERNS, so that where the new
    # scorer has no opinion the old first-match-wins answer is preserved.
    order: dict[str, int] = {}
    for index, (pattern, category) in enumerate(SPORT_PATTERNS):
        if category not in order and pattern.search(search_text):
            order[category] = index

    winner = max(scores, key=lambda c: (scores[c], -order.get(c, len(SPORT_PATTERNS))))
    if winner in _VETO_ONLY_CATEGORIES:
        return None
    return winner


# 🔴 #1109 — the football rules that say, in their own comments, that they are
# guesses: "Most common in NFL context", "Generic but usually NFL", "NFL/NBA
# draft". Every major league has a coach of the year, a wins total, a playoff
# spot and a draft, so a name carrying ONLY one of these phrases names no sport.
# Inside `categorize_by_rules` they still answer football — a caller that has a
# sport_key or a league word beside them is not guessing. A caller that has
# nothing else (an unmapped Kalshi ticker with no venue tag) asks
# `football_evidence_is_generic_only` before persisting that answer.
#
# Keyed by pattern SOURCE so the list above stays where it is; the guard test
# asserts every source here is still a football rule in SPORT_PATTERNS, so an
# edit to one of them reddens instead of silently dropping out of this set.
GENERIC_FOOTBALL_DEFAULT_SOURCES = frozenset({
    r"\b(head\s+)?coach.of.the.year\b",
    r"\b(most\s+)?wins?\s+(total|over|under)\b",
    r"\bplayoff\s+(berth|spot|appearance|contender)\b",
    r"\bdraft\s+(pick|order|lottery|#?\d+\s+overall)\b",
    r"\b(overall\s+pick|#\d+\s+pick|1st\s+pick|first\s+pick|draft\s+class)\b",
})


def football_evidence_is_generic_only(market_name: str) -> bool:
    """True when ``market_name``'s football evidence is ONLY the generic defaults.

    False when nothing points at football, or when anything specific does — a
    team, ``NFL``/``NCAAF``/``CFL``, a bowl, a football stat (passing yards,
    touchdowns). Only "a generic rule matched and nothing else said football"
    is True.
    """
    if not market_name:
        return False
    if detect_game_prop_sport(market_name) == "football":
        return False
    for pattern, category in _STRONG_EVIDENCE_PATTERNS:
        if category == "football" and pattern.search(market_name):
            return False
    generic_hit = False
    for pattern, category in SPORT_PATTERNS:
        if category != "football" or not pattern.search(market_name):
            continue
        if pattern.pattern not in GENERIC_FOOTBALL_DEFAULT_SOURCES:
            return False
        generic_hit = True
    return generic_hit


def categorize_by_rules(market_name: str, sport_key: Optional[str] = None) -> Optional[str]:
    """
    Try to categorize a market using regex pattern matching.

    Args:
        market_name: The name of the futures market
        sport_key: Optional sport key from the source (e.g., "basketball_nba_championship")

    Returns:
        Sport category string, or None if no pattern matches
    """
    # Build searchable text from sport key and market name
    search_text = " ".join(filter(None, [sport_key, market_name]))

    # Non-sport override: a political figure performing a civic action (visit,
    # pardon, etc.) is politics even if the name mentions a "golf club" venue or
    # an athlete. Runs before SPORT_PATTERNS so the incidental sport keyword
    # ("golf", "Tiger Woods") cannot win. An explicit source sport_key still
    # takes precedence below — those come from leagues, not free text.
    if not sport_key:
        override = _non_sport_override(market_name)
        if override:
            return override

    # Try prefix matching on sport_key first
    if sport_key:
        prefixes = {
            "americanfootball_": "football",
            "basketball_": "basketball",
            "baseball_": "baseball",
            "icehockey_": "hockey",
            "mma_": "mma",
            "boxing_": "boxing",
            "golf_": "golf",
            "tennis_": "tennis",
            "soccer_": "soccer",
            "politics_": "politics",
            "esports_": "esports",
            "motorsport_": "motorsports",
            "lacrosse_": "lacrosse",
            "cricket_": "cricket",
            "rugbyleague_": "rugby",
            "rugbyunion_": "rugby",
            "aussierules_": "aussierules",
            "horseracing_": "horse_racing",
        }
        for prefix, category in prefixes.items():
            if sport_key.startswith(prefix):
                return category

    # Try game prop detection (Team at Team: Stat)
    game_prop_sport = detect_game_prop_sport(market_name)
    if game_prop_sport:
        return game_prop_sport

    # Try regex pattern matching (includes team names, league names, keywords)
    # Must run BEFORE bare matchup detection — team name patterns are more
    # reliable than the seasonal inference that bare matchup uses.
    #
    # Scored, not first-match-wins: every matching pattern votes, weighted by how
    # much its matched text commits to the category (see score_sport_evidence).
    # A veto-only domain returns None here rather than falling through to bare
    # matchup inference, which would re-guess a sport we just proved it isn't.
    scores = score_sport_evidence(search_text)
    if scores:
        return _best_category(search_text)

    # Try bare matchup detection with seasonal inference (Team at Team)
    # Only used when no sport-specific keyword matched above.
    bare_matchup_sport = detect_bare_matchup_sport(market_name)
    if bare_matchup_sport:
        return bare_matchup_sport

    return None


def categorize_market(
    market_name: str,
    sport_key: Optional[str] = None,
    use_llm: bool = True,
) -> str:
    """
    Categorize a futures market into a sport category.

    Uses hybrid approach:
    1. Try pattern matching rules (fast, free)
    2. Fall back to LLM if rules don't match (smart, cached)
    3. Return "other" if all else fails

    Args:
        market_name: The name of the futures market
        sport_key: Optional sport key from the source
        use_llm: Whether to use LLM as fallback (default True)

    Returns:
        Sport category string (never None - defaults to "other")
    """
    # Try rules first
    category = categorize_by_rules(market_name, sport_key)
    if category:
        logger.debug(f"Categorized '{market_name}' as '{category}' via rules")
        return category

    # Fall back to LLM if enabled. Imported here, not at module scope — see the
    # note beside `logger` at the top of this file.
    from app.services import llm

    if use_llm and llm.is_available():
        category = llm.classify_futures_market(market_name)
        if category and category != "other":
            logger.info(f"Categorized '{market_name}' as '{category}' via LLM")
            return category
        elif category == "other":
            logger.debug(f"LLM categorized '{market_name}' as 'other'")
            return "other"

    logger.debug(f"Could not categorize '{market_name}', defaulting to 'other'")
    return "other"


# =============================================================================
# League detection
# =============================================================================

# Maps sport_key prefixes from The Odds API to standardized league abbreviations.
# Order: more specific keys first to avoid partial matches.
_SPORT_KEY_TO_LEAGUE: list[tuple[str, str]] = [
    # Basketball
    ("basketball_nba", "NBA"),
    ("basketball_wnba", "WNBA"),
    ("basketball_ncaab", "NCAAB"),
    ("basketball_wncaab", "WNCAAB"),
    ("basketball_euroleague", "EUROLEAGUE"),
    # Football
    ("americanfootball_nfl", "NFL"),
    ("americanfootball_ncaaf", "NCAAF"),
    ("americanfootball_cfl", "CFL"),
    ("americanfootball_xfl", "XFL"),
    # Baseball
    ("baseball_mlb", "MLB"),
    ("baseball_ncaa", "NCAA_BASEBALL"),
    # Hockey
    ("icehockey_nhl", "NHL"),
    # Soccer
    ("soccer_epl", "EPL"),
    ("soccer_usa_mls", "MLS"),
    ("soccer_spain_la_liga", "LA_LIGA"),
    ("soccer_germany_bundesliga", "BUNDESLIGA"),
    ("soccer_italy_serie_a_women", "SERIE_A_FEMMINILE"),
    ("soccer_italy_serie_a", "SERIE_A"),
    ("soccer_france_ligue_one", "LIGUE_1"),
    ("soccer_uefa_champs_league", "UCL"),
    ("soccer_uefa_europa_league", "EUROPA"),
    ("soccer_mexico_ligamx", "LIGA_MX"),
    ("soccer_brazil_campeonato", "BRASILEIRAO"),
    ("soccer_fifa_world_cup", "FIFA_WC"),
    # Golf
    ("golf_pga", "PGA"),
    ("golf_masters", "PGA"),
    ("golf_lpga", "LPGA"),
    # Tennis
    ("tennis_atp", "ATP"),
    ("tennis_wta", "WTA"),
    # MMA
    ("mma_mixed_martial_arts", "UFC"),
    # Motorsports
    ("motorsport_f1", "F1"),
    ("motorsport_nascar", "NASCAR"),
    ("motorsport_indycar", "INDYCAR"),
    # Cricket
    ("cricket_ipl", "IPL"),
    ("cricket_test", "ICC"),
    # Rugby
    ("rugbyleague_nrl", "NRL"),
    ("rugbyunion_six_nations", "SIX_NATIONS"),
    # Aussie Rules
    ("aussierules_afl", "AFL"),
    # Horse Racing
    ("horseracing_", "HORSE_RACING"),
]

# Regex patterns for detecting league from market name.
# Order: more specific patterns first. Each returns a standardized abbreviation.
LEAGUE_PATTERNS: list[tuple[re.Pattern, str]] = [
    # Basketball
    (re.compile(r"\b(nba|nba\s+finals|nba\s+championship)\b", re.I), "NBA"),
    (re.compile(r"\bwnba\b", re.I), "WNBA"),
    (re.compile(r"\b(ncaab|march\s*madness|ncaa\s+tournament|final\s+four|sweet\s+sixteen|elite\s+eight)\b", re.I), "NCAAB"),
    (re.compile(r"\b(wncaab|women.?s?\s+ncaa)\b", re.I), "WNCAAB"),
    (re.compile(r"\b(eastern|western)\s+conference\b", re.I), "NBA"),  # Ambiguous but usually NBA
    # Football
    (re.compile(r"\b(nfl|super\s*bowl|nfl\s+mvp)\b", re.I), "NFL"),
    (re.compile(r"\b(afc|nfc)\s+(championship|winner|east|west|north|south)\b", re.I), "NFL"),
    (re.compile(r"\b(ncaaf|college\s+football|heisman|cfp)\b", re.I), "NCAAF"),
    (re.compile(r"\b(rose|sugar|orange|cotton|peach|fiesta)\s+bowl\b", re.I), "NCAAF"),
    # Baseball
    (re.compile(r"\b(mlb|world\s+series|american\s+league|national\s+league)\b", re.I), "MLB"),
    (re.compile(r"\b(al|nl)\s+(mvp|cy\s*young|rookie|reliever)\b", re.I), "MLB"),
    # #3047: Kalshi titles its World Series event without the league's name
    # ("Pro Baseball Champion", KXMLB-26), so it keyed `baseball::` while every
    # other source keys `baseball:MLB:` and it could never fold with them —
    # Discover served the World Series twice. Only the CHAMPION phrase: "Toronto
    # pro baseball wins this season?" is not re-keyed by this line, nor is "Pro
    # Baseball Championship Series Matchup" (a pairs market; its bucket-mate in
    # the feed's one-survivor-per-key dedupe could shadow the World Series).
    (re.compile(r"\bpro\s+baseball\s+champion\b", re.I), "MLB"),
    # Hockey
    (re.compile(r"\b(nhl|stanley\s+cup)\b", re.I), "NHL"),
    (re.compile(r"\b(hart\s+trophy|vezina|calder|conn\s+smythe|norris\s+trophy|selke|rocket\s+richard)\b", re.I), "NHL"),
    # Soccer
    (re.compile(r"\b(epl|premier\s+league|english\s+premier)\b", re.I), "EPL"),
    (re.compile(r"\b(champions\s+league|ucl)\b", re.I), "UCL"),
    (re.compile(r"\b(europa\s+league)\b", re.I), "EUROPA"),
    (re.compile(r"\b(la\s+liga|spanish\s+league)\b", re.I), "LA_LIGA"),
    (re.compile(r"\bbundesliga\b", re.I), "BUNDESLIGA"),
    (re.compile(r"\bserie\s+a\b", re.I), "SERIE_A"),
    (re.compile(r"\bligue\s+1\b", re.I), "LIGUE_1"),
    (re.compile(r"\b(mls|major\s+league\s+soccer)\b", re.I), "MLS"),
    (re.compile(r"\bnwsl\b", re.I), "NWSL"),
    (re.compile(r"\bliga\s+mx\b", re.I), "LIGA_MX"),
    (re.compile(r"\bworld\s+cup\b(?!.*college)", re.I), "FIFA_WC"),
    (re.compile(r"\b(copa\s+america)\b", re.I), "COPA_AMERICA"),
    (re.compile(r"\b(ballon\s+d.or|pfa\s+player)\b", re.I), "EPL"),  # Typically EPL context
    # Golf
    (re.compile(r"\b(pga|pga\s+tour|pga\s+championship)\b", re.I), "PGA"),
    (re.compile(r"\b(masters|the\s+masters)\b", re.I), "PGA"),
    (re.compile(r"\blpga\b", re.I), "LPGA"),
    (re.compile(r"\b(liv\s+golf)\b", re.I), "LIV"),
    # Tennis
    (re.compile(r"\b(atp|atp\s+finals)\b", re.I), "ATP"),
    (re.compile(r"\bwta\b", re.I), "WTA"),
    (re.compile(r"\bwimbledon\b", re.I), "ATP"),
    (re.compile(r"\b(french\s+open|roland\s+garros)\b", re.I), "ATP"),
    (re.compile(r"\baustralian\s+open\b", re.I), "ATP"),
    (re.compile(r"\bdavis\s+cup\b", re.I), "ATP"),
    # MMA / Boxing
    (re.compile(r"\bufc\b", re.I), "UFC"),
    (re.compile(r"\b(bellator|pfl)\b", re.I), "MMA"),
    (re.compile(r"\bboxing\b", re.I), "BOXING"),
    # Motorsports
    (re.compile(r"\b(formula\s*1|f1)\b", re.I), "F1"),
    (re.compile(r"\bnascar\b", re.I), "NASCAR"),
    (re.compile(r"\bindycar\b", re.I), "INDYCAR"),
    (re.compile(r"\b(daytona\s+500)\b", re.I), "NASCAR"),
    (re.compile(r"\b(indy\s+500)\b", re.I), "INDYCAR"),
    # Cricket
    (re.compile(r"\b(ipl|indian\s+premier\s+league)\b", re.I), "IPL"),
    (re.compile(r"\b(cricket|t20|ashes|big\s+bash)\b", re.I), "ICC"),
    # Rugby
    (re.compile(r"\bnrl\b", re.I), "NRL"),
    (re.compile(r"\bsix\s+nations\b", re.I), "SIX_NATIONS"),
    (re.compile(r"\brugby\b", re.I), "RUGBY"),
    # Aussie Rules
    (re.compile(r"\bafl\b", re.I), "AFL"),
    # Horse Racing
    (re.compile(r"\b(kentucky\s+derby|preakness|belmont\s+stakes|breeders.cup|triple\s+crown)\b", re.I), "HORSE_RACING"),
    # Olympics
    (re.compile(r"\b(olympic|olympics)\b", re.I), "OLYMPICS"),
    # Esports
    (re.compile(r"\b(lol|league\s+of\s+legends)\b", re.I), "LOL"),
    (re.compile(r"\b(csgo|cs2)\b", re.I), "CSGO"),
    (re.compile(r"\b(dota)\b", re.I), "DOTA"),
    (re.compile(r"\bvalorant\b", re.I), "VALORANT"),
    # Politics / non-sports
    (re.compile(r"\b(election|president|congress|senate|governor)\b", re.I), "US"),
    # Entertainment / economics / tech / crypto — use category-level
    (re.compile(r"\b(oscar|emmy|grammy|golden\s+globe)\b", re.I), "AWARDS"),
]


_SPORT_TO_VALID_LEAGUES: dict[str, set[str]] = {
    "basketball": {"NBA", "WNBA", "NCAAB", "WNCAAB"},
    "football": {"NFL", "NCAAF"},
    "baseball": {"MLB"},
    "hockey": {"NHL"},
    "soccer": {"EPL", "UCL", "EUROPA", "LA_LIGA", "BUNDESLIGA", "SERIE_A",
               "SERIE_A_FEMMINILE",
               "LIGUE_1", "MLS", "NWSL", "LIGA_MX", "FIFA_WC", "COPA_AMERICA"},
    "golf": {"PGA", "LPGA", "LIV"},
    "tennis": {"ATP", "WTA"},
    "mma": {"UFC", "MMA"},
    "boxing": {"BOXING"},
    "cricket": {"IPL", "ICC"},
    "rugby": {"NRL", "SIX_NATIONS", "RUGBY"},
    "esports": {"LOL", "CSGO", "DOTA", "VALORANT"},
    "aussierules": {"AFL"},
}


def detect_league(
    market_name: str,
    sport_key: Optional[str] = None,
    sport_category: Optional[str] = None,
) -> Optional[str]:
    """
    Detect the league/competition for a futures market.

    For Odds API markets, trivially derives from sport_key.
    For Kalshi/Polymarket, parses from market name using regex patterns.
    When sport_category is known, constrains matches to valid leagues
    for that sport to prevent cross-sport contamination (e.g., esports
    "Masters" matching golf's PGA pattern).

    Args:
        market_name: The name of the futures market
        sport_key: Optional sport key from The Odds API
        sport_category: Optional sport category (e.g., "esports", "cricket")

    Returns:
        Standardized league abbreviation (e.g., "NBA", "NFL", "EPL"),
        or None if no league can be determined.
    """
    # Phase 1: Try sport_key prefix mapping (Odds API markets)
    if sport_key:
        for prefix, league in _SPORT_KEY_TO_LEAGUE:
            if sport_key.startswith(prefix):
                return league

    valid_leagues = _SPORT_TO_VALID_LEAGUES.get(sport_category) if sport_category else None

    # Phase 2: Try regex pattern matching on market name
    search_text = " ".join(filter(None, [sport_key, market_name]))
    for pattern, league in LEAGUE_PATTERNS:
        if pattern.search(search_text):
            if valid_leagues is None or league in valid_leagues:
                return league

    return None


# =============================================================================
# Olympic discipline extraction
# =============================================================================

# Regex for specific Olympic disciplines/events in market names.
# Used to make canonical keys more specific (e.g., "curling" instead of "championship").
_OLYMPIC_DISCIPLINE_RE = re.compile(
    r"\b("
    # Winter sports
    r"curling|figure\s*skating|speed\s*skating|short\s*track|"
    r"alpine\s*skiing|cross[\s-]?country(?:\s*skiing)?|biathlon|"
    r"bobsled|bobsleigh|luge|skeleton|freestyle(?:\s*skiing)?|snowboard(?:ing)?|"
    r"ski\s*jumping|nordic\s*combined|ski\s*mountaineering|"
    r"ice\s*hockey|"
    # Summer sports
    r"swimming|diving|water\s*polo|artistic\s*swimming|"
    r"track\s*(?:and|&)\s*field|athletics|gymnastics|"
    r"basketball|soccer|football|volleyball|beach\s*volleyball|"
    r"tennis|table\s*tennis|badminton|"
    r"boxing|wrestling|judo|taekwondo|karate|fencing|"
    r"archery|shooting|cycling|rowing|canoeing|sailing|surfing|"
    r"skateboarding|climbing|"
    r"weightlifting|equestrian|triathlon|"
    r"rugby\s*sevens|handball|field\s*hockey|"
    r"golf"
    r")\b",
    re.I,
)


def extract_olympic_discipline(market_name: str) -> Optional[str]:
    """
    Extract the specific Olympic discipline from a market name.

    Used to make canonical keys more specific for Olympic events.
    Without this, all Olympic events would share the same canonical key.

    Args:
        market_name: The name of the futures market

    Returns:
        Normalized discipline string (e.g., "curling", "figure_skating"),
        or None if no specific discipline is found.
    """
    match = _OLYMPIC_DISCIPLINE_RE.search(market_name)
    if not match:
        return None

    discipline = match.group(1).lower().strip()
    # Normalize: replace spaces/hyphens with underscores
    discipline = re.sub(r"[\s-]+", "_", discipline)
    # Skip overly generic terms
    if discipline in ("mens", "men_s", "womens", "women_s"):
        return None
    return discipline


# =============================================================================
# League → Sport Category inference
# =============================================================================

# Maps league abbreviations to sport categories. Used to upgrade markets
# stuck as "other" when league detection succeeds but sport detection didn't.
LEAGUE_TO_SPORT_CATEGORY: dict[str, str] = {
    # Basketball
    "NBA": "basketball",
    "WNBA": "basketball",
    "NCAAB": "basketball",
    "WNCAAB": "basketball",
    "EUROLEAGUE": "basketball",
    # Football
    "NFL": "football",
    "NCAAF": "football",
    "CFL": "football",
    "XFL": "football",
    # Baseball
    "MLB": "baseball",
    "NCAA_BASEBALL": "baseball",
    # Hockey
    "NHL": "hockey",
    # Soccer
    "EPL": "soccer",
    "UCL": "soccer",
    "EUROPA": "soccer",
    "LA_LIGA": "soccer",
    "BUNDESLIGA": "soccer",
    "SERIE_A": "soccer",
    "SERIE_A_FEMMINILE": "soccer",
    "LIGUE_1": "soccer",
    "MLS": "soccer",
    "NWSL": "soccer",
    "LIGA_MX": "soccer",
    "BRASILEIRAO": "soccer",
    "FIFA_WC": "soccer",
    "COPA_AMERICA": "soccer",
    # Golf
    "PGA": "golf",
    "LPGA": "golf",
    "LIV": "golf",
    # Tennis
    "ATP": "tennis",
    "WTA": "tennis",
    # MMA / Boxing
    "UFC": "mma",
    "MMA": "mma",
    "BOXING": "boxing",
    # Motorsports
    "F1": "motorsports",
    "NASCAR": "motorsports",
    "INDYCAR": "motorsports",
    # Cricket
    "IPL": "cricket",
    "ICC": "cricket",
    # Rugby
    "NRL": "rugby",
    "SIX_NATIONS": "rugby",
    "RUGBY": "rugby",
    # Aussie Rules
    "AFL": "aussierules",
    # Horse Racing
    "HORSE_RACING": "horse_racing",
    # Olympics
    "OLYMPICS": "olympics",
    # Esports
    "LOL": "esports",
    "CSGO": "esports",
    "DOTA": "esports",
    "VALORANT": "esports",
    # Non-sports (league-level keys for canonical key)
    "US": "politics",
    "AWARDS": "entertainment",
}


def infer_sport_from_league(league: Optional[str]) -> Optional[str]:
    """
    Infer the sport category from a detected league abbreviation.

    This allows markets categorized as 'other' to be re-categorized when
    league detection succeeds (e.g., market mentions 'Stanley Cup' → NHL → hockey).

    Args:
        league: League abbreviation (e.g., "NBA", "NFL", "EPL")

    Returns:
        Sport category string, or None if league is unknown.
    """
    if not league:
        return None
    return LEAGUE_TO_SPORT_CATEGORY.get(league.upper().strip())


# =============================================================================
# Season detection
# =============================================================================

# Leagues that use split-year seasons (e.g., 2025-26 for Oct-Jun)
_SPLIT_YEAR_LEAGUES = {
    "NBA", "WNBA", "NCAAB", "WNCAAB", "NHL", "EPL", "UCL", "EUROPA",
    "LA_LIGA", "BUNDESLIGA", "SERIE_A", "LIGUE_1", "MLS", "NWSL",
    "EUROLEAGUE", "LIGA_MX", "NRL", "AFL",
}

# Leagues that use single-year seasons (e.g., 2025 for Jan-Dec or Feb-Feb)
_SINGLE_YEAR_LEAGUES = {
    "NFL", "NCAAF", "MLB", "PGA", "LPGA", "LIV", "ATP", "WTA",
    "UFC", "MMA", "BOXING", "F1", "NASCAR", "INDYCAR", "IPL", "ICC",
    "HORSE_RACING", "OLYMPICS", "COPA_AMERICA", "FIFA_WC",
    "SIX_NATIONS", "RUGBY", "LOL", "CSGO", "DOTA", "VALORANT",
}

# Regex to find explicit year references in market names
_YEAR_PATTERN = re.compile(r"\b(20\d{2})\b")
_SPLIT_YEAR_PATTERN = re.compile(r"\b(20\d{2})[-/](20)?(\d{2})\b")


def detect_season(
    market_name: str,
    league: Optional[str] = None,
    resolution_date: Optional[datetime] = None,
) -> Optional[str]:
    """
    Detect the season for a futures market.

    Returns standardized season strings:
    - Split-year leagues: "2025-26" (NBA, NHL, EPL, etc.)
    - Single-year leagues: "2025" (NFL, MLB, PGA, etc.)
    - Non-sports: calendar year "2026"

    Args:
        market_name: The name of the futures market
        league: Detected league abbreviation
        resolution_date: When the market resolves

    Returns:
        Season string, or None if cannot determine.
    """
    # Try to find explicit split-year in market name (e.g., "2025-26", "2025/26")
    split_match = _SPLIT_YEAR_PATTERN.search(market_name)
    if split_match:
        start_year = int(split_match.group(1))
        end_suffix = split_match.group(3)
        return f"{start_year}-{end_suffix}"

    # Try to find explicit single year in market name
    year_matches = _YEAR_PATTERN.findall(market_name)

    if year_matches:
        # Use the first year found
        year = int(year_matches[0])

        # If league uses split-year format, convert
        if league and league in _SPLIT_YEAR_LEAGUES:
            # A market named "NBA Championship 2026" means the 2025-26 season
            # The year in the name is typically when the season ends
            return f"{year - 1}-{str(year)[2:]}"

        return str(year)

    # No explicit year — infer from resolution_date
    if resolution_date:
        year = resolution_date.year
        month = resolution_date.month

        if league and league in _SPLIT_YEAR_LEAGUES:
            # If resolves in Jan-Aug, it's the season that started the previous year
            if month <= 8:
                return f"{year - 1}-{str(year)[2:]}"
            else:
                return f"{year}-{str(year + 1)[2:]}"

        return str(year)

    return None


# =============================================================================
# Market type detection (for canonical key specificity)
# =============================================================================

# Ordered by specificity — more specific patterns first
_MARKET_TYPE_PATTERNS: list[tuple["re.Pattern[str]", str]] = [
    # League-specific awards
    (re.compile(r"\b(?:al|american\s+league)\s+cy\s+young\b", re.I), "al_cy_young"),
    (re.compile(r"\b(?:nl|national\s+league)\s+cy\s+young\b", re.I), "nl_cy_young"),
    (re.compile(r"\bcy\s+young\b", re.I), "cy_young"),
    (re.compile(r"\b(?:al|american\s+league)\s+mvp\b", re.I), "al_mvp"),
    (re.compile(r"\b(?:nl|national\s+league)\s+mvp\b", re.I), "nl_mvp"),
    (re.compile(r"\b(?:al|american\s+league)\s+rookie\b", re.I), "al_roy"),
    (re.compile(r"\b(?:nl|national\s+league)\s+rookie\b", re.I), "nl_roy"),
    # Sport-specific awards
    (re.compile(r"\bheisman\b", re.I), "heisman"),
    (re.compile(r"\bhart\s+trophy\b", re.I), "hart_trophy"),
    (re.compile(r"\bnorris\s+trophy\b", re.I), "norris_trophy"),
    (re.compile(r"\bvezina\b", re.I), "vezina"),
    (re.compile(r"\bcalder\s+trophy\b", re.I), "calder_trophy"),
    (re.compile(r"\bconn\s+smythe\b", re.I), "conn_smythe"),
    (re.compile(r"\bballon\s+d.or\b", re.I), "ballon_dor"),
    (re.compile(r"\bgolden\s+boot\b", re.I), "golden_boot"),
    (re.compile(r"\bgolden\s+glove\b", re.I), "golden_glove"),
    # Generic awards (must come after specific ones)
    (re.compile(r"\bmvp\b", re.I), "mvp"),
    (re.compile(r"\brookie\s+of\s+the\s+year\b", re.I), "roy"),
    (re.compile(r"\bdefensive\s+player\b", re.I), "dpoy"),
    (re.compile(r"\bsixth\s+man\b", re.I), "sixth_man"),
    (re.compile(r"\bmost\s+improved\b", re.I), "mip"),
    (re.compile(r"\bcoach\s+of\s+the\s+year\b", re.I), "coy"),
    (re.compile(r"\bclutch\s+player\b", re.I), "clutch_player"),
    # Market types
    (re.compile(r"\bwin\s+total|over.?under\s+wins\b", re.I), "win_totals"),
    (re.compile(r"\bmake\s+playoffs\b", re.I), "make_playoffs"),
    # #3047: a pennant is not the World Series. Both used to fall through to
    # "championship", so once the Kalshi World Series and pennants carried the
    # same season they shared one key with the World Series and the feed's
    # canonical dedupe could fold "American League Champion" into it (AL teams
    # sit in both top-outcome lists). "AL Central Champion" does not match — the
    # league word must touch "champion"/"pennant" — and stays a division row.
    (re.compile(r"\b(?:al|american\s+league)\s+(?:champion|pennant)", re.I), "al_pennant"),
    (re.compile(r"\b(?:nl|national\s+league)\s+(?:champion|pennant)", re.I), "nl_pennant"),
    (re.compile(r"\bdivision\s+(?:winner|champion)\b", re.I), "division_winner"),
    (re.compile(r"\bconference\s+(?:winner|champion|finals)\b", re.I), "conference_winner"),
    # Championship (fallback for sports markets)
    (re.compile(
        r"\bchampion|finals?\s+winner|super\s+bowl|world\s+series|stanley\s+cup"
        r"|pennant|nba\s+finals|nfc|afc\s+champion",
        re.I,
    ), "championship"),
]


# #9113: a player's destination market ("Steph Curry's Next Team", "Erling
# Haaland: Next Club", "NBA: Steph Curry Next Team", "Where will Cristiano
# Ronaldo go next?", "Max Verstappen's Next F1 Team") names no competition, so it fell through to the
# "championship" default and 80+ open ones shared their sport's catch-all key
# with the title race. The key then lied three ways: LAFC's team page read
# Neymar-to-LAFC as CHAMPIONSHIP 1%; Discover scored Kalshi-only "Steph Curry's
# Next Team" `multi_source` because a Polymarket row sat under
# `basketball::championship:2026`; and every player's market folded into every
# other's as one "question". Each player is his own question, so the type
# carries the player. "Next Team to Score" is a game prop — hence `(?!\s+to\b)`.
_PLAYER_DESTINATION_RES = (
    re.compile(
        r"^(?:[^:]*:\s*)?(?P<who>[^:]+?)(?:['’]s?)?\s*:?\s+next\s+(?:f1\s+)?(?:club|team)\b(?!\s+to\b)",
        re.I,
    ),
    re.compile(r"\bwhere\s+will\s+(?P<who>.+?)\s+go\s+next\b", re.I),
)


def detect_player_destination(name: str) -> Optional[str]:
    """``next_team_<player>`` for a player-destination market, else None."""
    for pattern in _PLAYER_DESTINATION_RES:
        match = pattern.search(name or "")
        if match:
            who = re.sub(r"[^a-z0-9]+", "_", match.group("who").casefold()).strip("_")
            if who:
                return f"next_team_{who}"
    return None


def detect_market_type(name: str) -> str:
    """
    Detect a normalized market type from the market name.

    Returns a specific type string for use in canonical market keys.
    More specific than the generic "championship" that was previously used
    for all sports markets.

    Returns:
        Normalized type string (e.g., "al_cy_young", "mvp", "championship")
    """
    destination = detect_player_destination(name)
    if destination:
        return destination
    for pattern, market_type in _MARKET_TYPE_PATTERNS:
        if pattern.search(name):
            return market_type
    return "championship"


# =============================================================================
# Canonical market key computation
# =============================================================================


def compute_canonical_market_key(
    llm_sport_category: Optional[str],
    llm_league: Optional[str],
    category: Optional[str],
    season: Optional[str],
) -> Optional[str]:
    """
    Compute a canonical market key for cross-source matching.

    Format: {sport_category}:{league}:{category}:{season}

    Only returns a key when we have enough axes to make a meaningful match.
    Missing sport_category or category will prevent key generation.

    Args:
        llm_sport_category: Sport/topic category (e.g., "basketball", "politics")
        llm_league: League abbreviation (e.g., "NBA", "NFL")
        category: Market type (e.g., "championship", "mvp")
        season: Season string (e.g., "2025-26", "2025")

    Returns:
        Canonical key string, or None if insufficient data.
    """
    sport = (llm_sport_category or "").lower().strip()
    league = (llm_league or "").upper().strip()
    cat = (category or "").lower().strip()
    szn = (season or "").strip()

    # Must have at least sport + category to form a meaningful key
    if not sport or not cat:
        return None

    # Generic non-sports keys without a league/domain axis collapse unrelated
    # public-interest markets (e.g. politics::championship:2026). Sports can
    # still use league-less championship keys because the sport axis is much
    # narrower and existing grouping depends on that fallback.
    sports_like_categories = {
        "baseball",
        "basketball",
        "football",
        "golf",
        "hockey",
        "mma",
        "olympics",
        "soccer",
        "tennis",
    }
    generic_market_categories = {"championship", "prediction", "other", "general"}
    if not league and sport not in sports_like_categories and cat in generic_market_categories:
        return None

    # Build key: use empty string for missing optional parts
    return f"{sport}:{league}:{cat}:{szn}"

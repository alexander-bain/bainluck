"""Politics & elections markets API endpoint.

Serves prediction-market political data from Kalshi and Polymarket,
organized into sub-themes: presidential 2028, congressional 2026,
gubernatorial, policy/legislation, Supreme Court, international.

Single endpoint returns the full response consumed by the frontend.
"""

import json
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import FuturesMarket, FuturesOutcome, FuturesOddsSnapshot
from app.services import get_db
from app.utils.cross_source_matching import (
    # #2427 — the deduping pair, not bare `clean_outcomes`: every row this file
    # builds must also lose a Polymarket `_yes`/`_no` leg that duplicates a rung
    # already on the same market. Aliased so all of this file's existing call
    # sites pass through it unchanged.
    clean_and_dedupe_outcomes as _clean_outcomes,
    find_cross_source_markets,
    group_markets_by_group_id,
    is_resolved as _is_resolved,
    is_same_question,
    source as _source,
)
from app.utils.feed_market_quality import hard_excluded_family
from app.utils.futures_liveness import (
    leg_is_graded,
    market_reads_settled,
)
from app.utils.kalshi_retention import PROVABLY_PURGED_AGE_DAYS
from app.utils.market_display_name import (
    PRESIDENTIAL_ELECTION_CALL_2028_ID,
    PRESIDENTIAL_INAUGURATION_2029_ID,
    clean_served_questions,
    futures_reader_name,
)
from app.utils.market_staleness import (
    expired_ladder_rungs,
    should_exclude_from_featured,
    stale_observation_keys,
)
from app.utils.ladder_headline import (
    ladder_outcomes_from_the_median,
    ladder_rows_from_the_median,
)
from app.utils.ladder_monotonicity import INC, parse_threshold
from app.utils.midterms_collection import outcome_key

logger = logging.getLogger(__name__)

router = APIRouter()

SPECIALTY_FIELD_MASS_MIN = 0.9

# ---------------------------------------------------------------------------
# Sub-theme classification
# ---------------------------------------------------------------------------

# #9477 residual — `kxelection` is gone from this table, and from classification
# altogether. Its only two series ever, on production 2026-09-28, are
# KXELECTIONEMERGENCY ("Will Trump declare an election emergency?") and
# KXELECTIONBILL ("Will the SAVE America Act become law?"): an administration
# question and a bill, both Policy by NAME. The prefix filed them presidential
# ahead of any name line, so once #9477 moved the administration out of the
# 2028 race they were the two Trump-administration questions left in its
# Related Markets pool. Both rows carry `llm_sport_category = 'politics'`, so
# the category arm still fetches them and the LIKE arm bought nothing (#9165).
# 🔴 Do not restore it as a label: "election" is not "presidential election",
# and the name lines read the difference.
_THEME_BY_TICKER: list[tuple[str, str]] = [
    ("kxsenate", "congressional"),
    ("kxhouse", "congressional"),
    ("kxcongress", "congressional"),
    ("kxscotus", "scotus"),
    ("kxsupremecourt", "scotus"),
    ("kxtariff", "policy"),
    ("kximpeach", "policy"),
]

# #8038 — the two national chamber-control markets, anchored by TICKER, and
# deliberately NOT part of `_THEME_BY_TICKER` above.
#
# `CONTROLH-2026` ("Which party will win the U.S. House?", volume_24h 982,211 —
# twenty-three times its Senate twin) reached `/politics` classified "other", so
# `_find_chamber_control` — which searches only `congressional_markets` — could
# never see it, and the page published a SENATE CONTROL card with no HOUSE card
# beside it. `CONTROLS-2026` only ever arrived by luck: the name "…U.S. Senate?"
# matches the `\bsenate\b` arm of `_THEME_BY_NAME`, while "…U.S. House?" matches
# nothing, because that rule's house arm is deliberately `house\s*(?:of\s*rep|seat)`.
#
# 🔴 DO NOT "fix" this by loosening that arm to a bare `\bhouse\b`. What the
# narrowness actually buys was measured, and it is not the obvious thing:
# "White House" is already safe (the presidential arm claims it two lines into
# `_THEME_BY_NAME`) and "housing" is already safe (no word boundary). The
# population it protects is FOREIGN AND STATE chambers — every open market
# naming "House of Representatives" on 2026-09-22 was Dutch, Nepali, Texan,
# Nigerian or Malaysian, and `_THEME_BY_NAME` has no Nepal or Malaysia entry to
# catch them on its international arm. A bare `\bhouse\b` files a Nepali general
# election under US Congressional. The ambiguity lives in the NAME, so the
# repair belongs where the name is not consulted: the ticker.
#
# 🔴 SEPARATE LIST, BECAUSE `_THEME_BY_TICKER` HAS A SECOND CONSUMER. That table
# is also spread into the market-selection query as
# `external_id.like(f"{prefix.upper()}%")`, and those arms cannot use an index —
# the comment on that query records `market_query` as the dominant stage of the
# cold build (7,332ms of 10,437ms), a path a reader takes on a cold cache. Both
# rows carry `llm_sport_category = 'politics'` (measured 2026-09-22), so the
# category arm already fetches them and a LIKE arm would add scan cost for zero
# additional rows. What was missing is CLASSIFICATION, so only classification is
# added. `test_every_ticker_prefix_still_reaches_the_query`'s cost ratchet stays
# exactly as it was.
#
# Hyphenated on purpose: `CONTROLS` is an English word and would claim any
# future `CONTROLSOMETHING-*` series; `controls-` can only match this family.
#
# #9165 — `kxpres`, `kxgov` and `kxbill` moved here from `_THEME_BY_TICKER`, and
# for the opposite reason: their LIKE arms bought ONLY rows that are not
# politics. A Kalshi series prefix is not a word (#7298 is the entertainment
# twin): `KXPRES%` also matches the Presidents Cup (`KXPRESCUP*`, golf — "Presidents
# Cup: Hole-in-One" was served in `themes.presidential.side_markets` and
# rendered on the iPhone during the Cup), `KXBILL%` matches the Billboard charts
# (`KXBILLBOARD*`, entertainment) and `KXGOV%` matches government budget-balance
# and spending series (`KXGOVBAL`, `KXGOVTSPEND`, economics). Measured on
# production 2026-09-27, every open row these three arms fetched that the
# category arm did not was one of those: 22 golf, 4 Billboard, 7 economics and
# one culture row (`KXPRESENDORSEMUSKD`). Every real presidential, governor and
# bills series carries `llm_sport_category = 'politics'`, so the category arm
# fetches them and the prefix still labels them here — no politics row changes
# theme, and the cold build loses three unindexable arms.
#
# #9171 — the same collision inside the category arm, so no query change can
# reach it: `KXGOVT*` is Kalshi's federal-GOVERNMENT family, tagged `politics`,
# and the bare `kxgov` label filed "How much government spending will Trump cut
# before 2027?" as the second card under Gubernatorial. Each non-governor series
# is NAMED, ahead of `kxgov` (first match wins). 🔴 Never widen these to a
# `kxgovt` prefix: `KXGOVTXNOMD` is the Texas governor nominee, and a Tennessee
# race would be `KXGOVTN`.
_THEME_BY_TICKER_CLASSIFY_ONLY: list[tuple[str, str]] = [
    ("controlh-", "congressional"),
    ("controls-", "congressional"),
    # #9477 — `KXPRESS*` is the White House press office (KXPRESSSEC, the
    # Press Secretary; KXPRESSBRIEFINGCOUNT, "Number of White House Press
    # Briefings in Sep 2026?"), not a presidential race: the same prefix
    # collision as `KXPRESCUP*` above.
    ("kxpress", "policy"),
    ("kxpres", "presidential"),
    ("kxgovtcuts", "policy"),        # How much government spending will Trump cut?
    ("kxgovtshut", "policy"),        # KXGOVTSHUTDOWN, KXGOVTSHUTLENGTH
    ("kxgovtfunds", "policy"),       # Senators voting for the next funding bill
    ("kxgovtspend", "policy"),       # Government spending increase
    ("kxgovaikillswitch", "policy"),  # a government AI kill switch
    ("kxgovbal", "other"),           # a country's budget balance (FRA, China, …)
    ("kxgov", "gubernatorial"),
    ("kxbill", "policy"),
]

_THEME_BY_NAME: list[tuple[re.Pattern, str]] = [
    # International FIRST — prevents foreign presidential elections from matching "presidential"
    # (#9193: `russia|russian|putin` were missing, so "Putin out as President of Russia"
    # was a presidential Related Market and the Ukraine front-line questions sat in Other.)
    (re.compile(
        r"\b(?:uk\s*election|france|french|germany|german|canada|canadian|brazil|brazilian|"
        r"mexico|mexican|australia|australian|india|indian|japan|japanese|"
        r"colombia|colombian|chile|chilean|argentina|argentin|nigeria|nigerian|"
        r"south\s*africa|turkey|turkish|poland|polish|ukraine|ukrainian|russia|russian|putin|"
        r"israel|israeli|iran|iranian|taiwan|taiwanese|philippines|filipino|"
        r"indonesia|indonesian|egypt|egyptian|south\s*korea|korean|"
        r"italy|italian|spain|spanish|netherlands|dutch|"
        r"eu\s*election|european|nato|un\s*general|g7|g20|foreign\s*policy|"
        # `eu`, `kyiv` and `zelensk…` (#9193 residual): "What countries will hold
        # referenda on leaving the EU?" and "Will any aircraft land or take off
        # at Kyiv Boryspil Airport…?" sat in Other — no country word above.
        r"eu|kyiv|zelensk\w*|"
        # `venezuela` (#9477): "Will Trump endorse María Corina Machado for
        # Venezuela president in 2026?" was a 2028 Related Market on "president".
        r"venezuela|venezuelan|"
        # #9477 — the countries whose "…out as President of X?" or "X
        # presidential election winner?" reached the 2028 race on the word
        # "president" (2026-09-28: Peru, Cuba, both Congos, Lebanon, Estonia,
        # Kosovo, Bosnia, Serbia, Bulgaria, Ghana, Moldova, Mongolia, Portugal,
        # Costa Rica, Gambia, Cape Verde, the Palestinian presidency, Saxony-
        # Anhalt's Minister-President, the ECB). `philippine` because the venue
        # writes "Philippine presidential election winner?", not "Philippines".
        r"peru|peruvian|cuba|congo|drc|lebanon|lebanese|estonia|estonian|"
        r"kosovo|bosnia|herzegovina|srpska|serbia|serbian|bulgaria|bulgarian|"
        r"ghana|ghanaian|moldova|moldovan|mongolia|mongolian|portugal|portuguese|"
        r"costa\s*rica|costa\s*rican|gambia|gambian|cape\s*verde|palestine|palestinian|"
        r"philippine|new\s*zealand|nz|saxony|ecb)\b", re.I,
    ), "international"),
    # #9477 — there is no candidate-NAME line here any more. It read
    # `trump|biden|desantis|harris|newsom|haley|ramaswamy|kennedy|rfk` as
    # presidential, and on 2026-09-28 it claimed 578 open rows (296 question
    # groups). Every one that is about the race also carries a word the line
    # below reads ("presidential run", "President", "2028 … nominee"), so the
    # names added only the wrong ones: the sitting administration ("Will Trump
    # try to fire Powell…", "Who will join Trump's sovereign wealth fund…"),
    # a building ("Kennedy Center demolition…"), a county ("Harris County
    # Judge winner?"), a governor's race ("Ohio Governor election: Vivek
    # Ramaswamy…") and a cabinet post ("RFK Jr. Out…") — the 2028 board's
    # Related Markets were six of them. The administration now lands in
    # Policy through the `trump` line at the BOTTOM of this list, after every
    # topic line has had its say. 🔴 Do not restore a name line to catch a
    # future "Will <name> run?": `run\s+for\s+president` is below, and a
    # name alone cannot tell a candidacy from a news story.
    #
    # White House STAFF and PRESS are the office, not the race, and they must
    # decide before `white\s*house` below claims them: "When will Trump
    # announce a new White House Press Secretary?", "Will Trump attend any
    # White House Correspondents Dinner?", "Trump bans more news outlets from
    # White House…", "How many presidential actions will Trump take this week?"
    (re.compile(r"\b(?:press\s+secretary|correspondents|news\s+outlets?|presidential\s+actions?)\b", re.I), "policy"),
    # #9477 — the presidential line below is the US RACE, and the word
    # "president" alone does not say so. On 2026-09-28 it filed 464 open rows
    # there; these lines take the ones that name some OTHER presidency, a
    # House seat, a state office, or the sitting administration, before it
    # can. Each is a class measured on the production pool, not a row list.
    #
    # Someone else's president: an organisation ("Gianni Infantino out as
    # President of FIFA", "Next President of Lucasfilm", "…of the Federal
    # Reserve Bank of Atlanta", "Shawn Fain … UAW President", "Real Madrid:
    # Florentino Pérez Out as President", "Chicago Board of Education
    # President winner?") or a tribal nation ("Navajo Nation presidential
    # election winner?"). A foreign country's president is International,
    # above. Before the administration line, which reads "out as president".
    (re.compile(
        r"\bpresident\s+of\s+(?!the\s+united\s+states\b|the\s+u\.?s\.?\b)|"
        r"\b(?:uaw|real\s+madrid|board\s+of\s+education|navajo)\b", re.I,
    ), "other"),
    # The sitting presidency, not the next one: "Trump out as President
    # before 2027?", "Donald Trump announces departure as President?",
    # "Who will receive the Presidential Medal of Freedom in 2026?", "Natalie
    # Harp out as Special Assistant to the President…", "Will Trump repeal
    # Presidential term limits in 2026?", "Will Trump post "President Xi"…".
    (re.compile(
        r"\b(?:(?:out|departure)\s+as\s+president|medal\s+of\s+freedom|"
        r"to\s+the\s+president|presidential\s+term\s+limits|president\s+xi)\b", re.I,
    ), "policy"),
    # A past race or a book is neither: "…Joe Biden used Ambien before the
    # 2024 presidential debate?", "When will Biden release his presidential
    # memoir?".
    (re.compile(r"\b(?:(?:2016|2020|2024)\s+presidential|presidential\s+memoir)\b", re.I), "other"),
    (re.compile(r"\bsupreme\s+court\s+justices?\b", re.I), "scotus"),
    # A House seat's nominee or primary is written with its district code —
    # "TX-38 Democratic nominee?", "Margin of victory in the NJ-11 special
    # Democratic primary?", "Who will advance from the CA-22 primary?" — which
    # "nominee" and "primary" below would file presidential (134 open rows).
    # Only the nominee/primary rows: a bare "WA-09 House Election Winner" never
    # reached the race and stays where it is. The code is case-SENSITIVE and
    # closed over the real state codes, so "COVID-19" can never read as a seat.
    (re.compile(
        r"^(?=.*\b(?i:nominee|primar(?:y|ies))\b)"
        r"(?=.*\b(?:A[KLRZ]|C[AOT]|D[CE]|FL|GA|HI|I[ADLN]|K[SY]|LA|M[ADEINOST]|"
        r"N[CDEHJMVY]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[AT]|W[AIVY])-(?:\d{1,2}|AL)\b)"
    ), "congressional"),
    # A state office's primary or nominee: "Illinois Democratic Comptroller
    # nominee?", "Illinois Republican Attorney General nominee?", "California
    # Insurance Commissioner primary: who will advance?".
    (re.compile(
        r"\b(?:comptroller|insurance\s+commissioner|attorney\s+general\s+(?:nominee|primary))\b", re.I,
    ), "other"),
    # A ballot measure that says "primary": "Massachusetts passes jungle
    # primary ballot measure?", "Will Wyoming vote to exempt 50% of
    # primary-home assessed value?".
    (re.compile(r"\bprimary(?:\s+ballot\s+measure|[-\s]home)\b", re.I), "policy"),
    # #9193 — `primary` is not a presidential word on its own: here it filed
    # "Texas Senate primary: which counties will Paxton win?" as the first
    # Related Market under the 2028 nominee race, with 15 more Senate and five
    # Governor primaries. It is the fallback line below the governor arm, so the
    # chamber or office a primary names decides first; a bare "2028 South
    # Carolina Democratic primary winner?" still falls through to presidential.
    # `midterms?` because every venue writes the plural ("…win in the
    # Midterms?"); the singular left 53 open midterm markets in Other. It sits
    # below the governor arm, which now reads the plural too, so "Which party
    # will hold more governorships after the midterms?" is a governor question.
    # `third term` (#9477): "Will Trump run for a third term?" is the one
    # 2028 question the removed name line caught that no word here did.
    # `white house` is no longer a word of the race (#9477): every open row that
    # carried it on 2026-09-28 was the administration — visits ("Mamdani
    # visits the White House by…?", the Super Bowl champions), staff ("Susie
    # Wiles out as White House Chief of Staff…", "Natalie Harp White House
    # departure announced?"), briefings and post counts. Only "win the White
    # House" / "occupant of the White House" is the race; the rest falls to
    # the Policy line just below.
    (re.compile(r"\b(?:president|presidential|2028\s*election|(?:win|occupant\s+of)\s+the\s+white\s+house|nominee|run\s+for\s+president|(?:third|3rd)\s*term)\b", re.I), "presidential"),
    (re.compile(r"\bwhite\s*house\b", re.I), "policy"),
    # `senators?` and `the\s+house` for the same reason as `midterms?`: venues
    # write "How many Senators will vote for the Clarity Act?" and "Will the
    # House pass a cap on federal student loan interest rates?", and both sat
    # in Other while "Senate passes Clarity Act by...?" sat here. Measured over
    # all 7,971 open pool rows 2026-09-28: 23 move, every one a Congress
    # question (20 from Other, 3 "…the House pass a reconciliation bill" from
    # Policy). "White House" is claimed by the presidential line above, and a
    # foreign parliament by the international line first. "the House of …"
    # is refused: every live "House of Representatives" market is a foreign or
    # state chamber (#8038 pins that), and none of the 23 needs the phrase.
    # One mover is Polymarket's "Which party will win the House in 2026?",
    # which now meets Kalshi's CONTROLH-2026 in `_best_control` exactly as the
    # Senate twins already meet there.
    (re.compile(r"\b(?:senate|senators?|house\s*(?:of\s*rep|seat)|the\s+house(?!\s+of\b)|congress|2026\s*election)\b", re.I), "congressional"),
    # A Federal Reserve governor is not a state governor. Without this line
    # "Lisa Cook out as Fed Governor by October 31?" files under Gubernatorial
    # on the word "Governor" alone. Sits beside the federal-appointment line
    # below (`cabinet|secretary of|ambassador`), which is the same class.
    # `chair or` (#9477): "Will Trump try to fire Powell as Fed Chair or
    # Governor?" reached this list once the name line stopped claiming it.
    (re.compile(r"\bfed(?:eral\s*reserve)?\s*(?:chair\s*(?:or|and|/)\s*)?governor(?:s|ship)?\b", re.I), "policy"),
    (re.compile(r"\b(?:governors?|governorships?|gubernatorial)\b", re.I), "gubernatorial"),
    (re.compile(r"\bmidterms?\b", re.I), "congressional"),
    # #9477 — a primary is the 2028 race only when it says 2028 ("2028 South
    # Carolina Democratic primary winner?"). Every other open primary is this
    # cycle's — "Trump-endorsed May primary candidates combo", "Which Georgia
    # primary elections will have a first-round winner?" — the midterms'.
    (re.compile(r"^(?=.*\b2028\b).*\bprimar(?:y|ies)\b", re.I), "presidential"),
    (re.compile(r"\bprimar(?:y|ies)\b", re.I), "congressional"),
    (re.compile(r"\b(?:supreme\s*court|scotus|justice|roe|overturn)\b", re.I), "scotus"),
    (re.compile(r"\b(?:bill|legislation|executive\s*order|policy|tariff|immigration|gun|abortion|cannabis|marijuana|legalize|ban|mandate|regulation)\b", re.I), "policy"),
    (re.compile(r"\b(?:popular\s*vote|electoral\s*college)\b", re.I), "presidential"),
    # #9477 — approval is the SITTING president's ("How high will Trump's
    # approval rating get before 2027?", "Trump's approval rating on Oct 2,
    # 2026?"): about twenty open rows, every one of them the administration,
    # and two of them the 2028 board's Related Markets.
    (re.compile(r"\b(?:approval\s*rating|favorab)\b", re.I), "policy"),
    # `be confirmed as`, `u.s. attorney`, `become law` (#9193 residual): "When will
    # James McDonald be confirmed as SDNY U.S. attorney?" and "Which ICE
    # reforms will become law in 2026?" sat in Other beside the ambassador
    # confirmations and farm-bill questions this line already files as Policy.
    (re.compile(r"\b(?:cabinet|secretary\s*of|attorney\s*general|cia|fbi\s*director|ambassador|be\s+confirmed\s+as|u\.s\.\s*attorney|become\s+law|signed\s+into\s+law)\b", re.I), "policy"),
    # #9477 — LAST, on purpose: a question about the sitting administration
    # ("Will Trump abolish the Department of Education?", "Who will Trump
    # pardon?", "RFK Jr. Out by December 31?") is Policy, the section that
    # already holds "How much government spending will Trump cut?" (#9171).
    # Every topic line above decides first, so "Will Congress override
    # Trump's veto?" stays Congressional and "Will the Supreme Court rule in
    # favor of Trump's tariffs?" stays SCOTUS.
    (re.compile(r"\b(?:trump|rfk)\b", re.I), "policy"),
]

# The country line, by name, for `_classify_theme`'s `KXPRES*` check (#9477).
# It is the list's first line so a foreign presidency never reaches the race;
# the guard test holds both facts.
_INTERNATIONAL_RE: re.Pattern = _THEME_BY_NAME[0][0]


_NON_POLITICS_RE = re.compile(
    r"\b(?:billboard|spotify|grammy|oscar|emmy|rotten\s*tomatoes|box\s*office"
    r"|vix|s&p|nasdaq|oil|crude|fed\s*rate|cpi|gdp|unemployment|inflation"
    r"|temperature|weather|hurricane|rainfall"
    r"|nba|nfl|mlb|nhl|pga|ufc|mma|tennis|soccer|cricket)\b",
    re.I,
)


def _is_non_politics(market: FuturesMarket) -> bool:
    return bool(_NON_POLITICS_RE.search(market.name or ""))


# The places that actually elect a governor: the 50 states plus the five
# inhabited territories. DC is absent deliberately — it elects a Mayor.
_US_GOVERNORSHIPS = frozenset(
    s.casefold()
    for s in (
        "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado",
        "Connecticut", "Delaware", "Florida", "Georgia", "Hawaii", "Idaho",
        "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky", "Louisiana",
        "Maine", "Maryland", "Massachusetts", "Michigan", "Minnesota",
        "Mississippi", "Missouri", "Montana", "Nebraska", "Nevada",
        "New Hampshire", "New Jersey", "New Mexico", "New York",
        "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon",
        "Pennsylvania", "Rhode Island", "South Carolina", "South Dakota",
        "Tennessee", "Texas", "Utah", "Vermont", "Virginia", "Washington",
        "West Virginia", "Wisconsin", "Wyoming",
        "American Samoa", "Guam", "Northern Mariana Islands", "Puerto Rico",
        "U.S. Virgin Islands", "US Virgin Islands",
    )
)

# The title shape every venue uses for a first-level-subdivision executive
# race, here and abroad: "<place> Governor Election Winner", "<place> Governor
# winner?", "<place> Gubernatorial Election Winner".
#
# `lieutenant` is optional INSIDE the pattern rather than left to the place
# phrase, and that is the whole reason this was measured before it was
# written: ten real US races — "Alabama Lieutenant Governor Election Winner",
# Arkansas, California, Georgia, Idaho, Nevada, Oklahoma, Rhode Island, Texas,
# Vermont — have a leading phrase that is not a bare state name, and a rule
# that reads it as one ships all ten abroad.
#
# The place phrase is capped at four words (the longest real ones are "Rio
# Grande do Norte" and "Northern Mariana Islands") and every word must be
# capitalised or a Portuguese/Spanish connector. Both guards exist to stop
# `.+?` swallowing a sentence: without them "Will Trump endorse the Ohio
# Governor Election Winner" parses its place as "Will Trump endorse the Ohio"
# and, finding no US state, calls a US market international.
#
# The place repetition is LAZY (`{0,3}?`). Greedy, it wins the whole phrase
# before the optional `lieutenant` group is ever tried, so "Alabama Lieutenant
# Governor winner?" parses its place as "Alabama Lieutenant" and the guard
# above fails open on the exact ten races it was written for.
#
# #9193 residual — the other statewide executive offices ride the same shape:
# "Georgia Secretary of State Election Winner", "Georgia Attorney General
# winner?", "Iowa Secretary of Agriculture winner?". Without them the policy
# line's `secretary of|attorney general` arm (written for federal
# appointments) filed 73 open state-election races under Policy, three of them
# on the served page, and the international line filed New Mexico's two under
# International on the word "Mexico". They are first-level-subdivision
# executive races, the definition this section already uses for lieutenant
# governor. Measured over all 7,987 open pool rows 2026-09-28: 111 move, each
# one by these three #9193-residual edits and each one to the right section.
_PLACE_LED_GOV_RACE_RE = re.compile(
    r"^(?P<place>[^\s]+(?:\s+[^\s]+){0,3}?)\s+"
    r"(?:(?:lieutenant\s+)?(?:governor|gubernatorial)"
    r"|attorney\s+general|secretary\s+of\s+(?:state|agriculture))\s+"
    r"(?:election\s+)?winner\s*\??$",
    re.I,
)

_PLACE_CONNECTORS = frozenset({"de", "do", "da", "dos", "das", "del", "la", "of"})


def _place_led_gov_race_is_us(name: str) -> bool | None:
    """Is this a place-led governor race, and if so is the place American?

    Returns None when the title is not that shape at all, which means "I have
    nothing to say" — the caller leaves such a title to the ordinary name
    patterns. `False` is a positive finding, not a lookup miss: the title
    names a governorship and it is not one of ours.
    """
    match = _PLACE_LED_GOV_RACE_RE.match((name or "").strip())
    if match is None:
        return None
    place = match.group("place").strip()
    words = place.split()
    if not all(w[:1].isupper() or w.casefold() in _PLACE_CONNECTORS for w in words):
        return None
    return place.casefold() in _US_GOVERNORSHIPS


def _classify_theme(market: FuturesMarket) -> str:
    ext = (market.external_id or "").lower()
    name = market.name or ""
    for prefix, theme in (*_THEME_BY_TICKER, *_THEME_BY_TICKER_CLASSIFY_ONLY):
        if ext.startswith(prefix):
            # #9477 — Kalshi files every country's presidential election under
            # `KXPRES*` (KXPRESTAIWAN, KXPRESTURKEYR1, KXPRESNIGERIA), so the
            # prefix says "a presidential election", not "ours". The country
            # the name gives decides, as it does for a ticker-less row.
            if theme == "presidential" and _INTERNATIONAL_RE.search(name):
                return "international"
            return theme
    # Decide a place-led race by WHOSE governorship it is, before the name
    # patterns below can assert a US one from the word "governor" alone.
    # Those patterns recognise a foreign contest only by a country word, and
    # "São Paulo Governor Election Winner" never says Brazil (#7240).
    is_us_race = _place_led_gov_race_is_us(name)
    if is_us_race is not None:
        return "gubernatorial" if is_us_race else "international"
    for pat, theme in _THEME_BY_NAME:
        if pat.search(name):
            return theme
    return "other"


# ---------------------------------------------------------------------------
# Party detection for presidential candidates
# ---------------------------------------------------------------------------

_R_NAMES = {
    "trump", "vance", "desantis", "haley", "ramaswamy", "pence", "scott",
    "youngkin", "christie", "burgum", "rubio", "cotton", "cruz", "noem",
    "lake", "stefanik", "hawley", "paul", "pompeo", "hutchinson", "elder",
    "hurd", "mccarthy", "mcconnell", "ernst", "thune", "sununu", "kemp",
    "abbott", "vivek",
}
_D_NAMES = {
    "biden", "harris", "newsom", "whitmer", "pritzker", "buttigieg",
    "shapiro", "warnock", "booker", "klobuchar", "warren", "sanders",
    "ocasio-cortez", "beshear", "moore", "kelly", "ossoff", "fetterman",
    "schiff", "pelosi", "schumer", "cortez masto", "duckworth", "aoc",
    "pete", "kamala", "gavin", "gretchen", "josh shapiro", "wes moore",
}


# A party-specific contest answers the party question for every name in its
# field: a candidate in the Democratic nomination race is a Democrat because
# that is what the race IS, whether or not `_D_NAMES` has heard of them.
_CONTEST_PARTY = {"dem_primary": "D", "gop_primary": "R"}


def _detect_party(name: str, fallback: str = "") -> str:
    """The party this name is EVIDENCED to belong to, else `fallback`.

    #7228: the fall-through used to `return "I"`, so every name the two
    allowlists had not heard of was *asserted* to be an Independent — four
    sitting Democrats were badged `I` inside the Democratic-nominee ladder.
    A miss now costs a missing badge (`""`) or whatever the caller knows from
    the contest, never a false claim about a real person. `I` is a positive
    verdict again: it needs the name to say so.
    """
    name_lower = name.lower().strip()
    if "republican" in name_lower or "(r)" in name_lower:
        return "R"
    if "democrat" in name_lower or "(d)" in name_lower:
        return "D"
    if "independent" in name_lower or "(i)" in name_lower:
        return "I"
    for r in _R_NAMES:
        if r in name_lower:
            return "R"
    for d in _D_NAMES:
        if d in name_lower:
            return "D"
    return fallback


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _normalize_outcome_probs(
    outcomes: list[dict], key: str = "prob", *, decimals: int = 1
) -> None:
    """Normalize probabilities in-place when independent binary markets sum > 105%.

    Kalshi/Polymarket create separate "Will X win?" binary markets for each
    candidate.  Raw probabilities can sum well over 100%.  When displayed as a
    ranked list, divide each by the sum so they total ~100%.

    Only call this for MUTUALLY-EXCLUSIVE fields (exactly one winner).  For
    non-mutually-exclusive PARTICIPATION families (golf make-cut/top-N, where many
    outcomes are simultaneously true and the set sums to many multiples of 100%),
    normalizing squashes an honest 86%-to-make-the-cut down to ~1% (#199, The Open
    marquee rail).  The display wrapper (outcome_display.normalize_display_probs)
    gates on FuturesMarket.mutually_exclusive so this never runs on those.

    See also: feed.py BR27 fix for the same class of bug on the Discover feed.

    ``decimals`` (#7586) is the precision of the written PERCENT. ``/politics``
    prints this column itself and keeps its one decimal. A caller that hands the
    value on to a client which rounds it AGAIN must not take the one decimal:
    0.88 / 1.365 is 64.47%, the one-decimal write says 64.5, and the client's
    half-up rounds that to 65 beside a card that prints 64 off the same leg.
    ``normalize_display_probs`` passes 2, i.e. the feed card's 4dp on 0-1.
    """
    prob_sum = sum(o.get(key, 0) or 0 for o in outcomes)
    if prob_sum > 105:  # 105% threshold (same as feed.py's 1.05 on 0-1 scale)
        for o in outcomes:
            if o.get(key):
                o[key] = round(o[key] / prob_sum * 100, decimals)


# Leading \d guards against matching a bare comma; \d[\d,]* matches integer part.
_LADDER_TIE_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _order_numeric_top_outcomes(outcomes: list[dict]) -> list[dict]:
    """Order threshold-ladder top_outcomes by threshold when all rows share one shape (#12093)."""
    if len(outcomes) < 2:
        return outcomes
    keyed = []
    shapes = set()
    for o in outcomes:
        label = (o.get("name") or "").strip()
        parsed = parse_threshold(label)
        if parsed is None or parsed[0] != (0, len(label)):
            return outcomes
        shapes.add(_LADDER_TIE_NUMBER_RE.sub("#", label.lower()))
        keyed.append((o, parsed[1], parsed[2]))
    if len(shapes) != 1:
        return outcomes
    descending = keyed[0][2] == INC
    return [o for o, _, _ in sorted(keyed, key=lambda t: t[1], reverse=descending)]


def _market_row(
    market: FuturesMarket, *, now: datetime, from_the_middle: bool = False
) -> dict | None:
    """One /politics row: the question, its leader, and its top three rungs.

    ``from_the_middle`` (#6704) is the section cards' own: a ladder's three rungs
    then start at the one the market leans on ("At least 56 · 55%") and not at
    the easiest ("At least 40 · 99%"). The website and the app both print the
    first row large, and the section sorts by its ``prob``. The two-venue
    comparison does not ask for it: it compares easiest rungs.

    🔴 A RUNG WHOSE OWN DEADLINE HAS PASSED SORTS LAST (#3758).

    This sorted on `current_probability` alone, and a "When will X happen?"
    ladder prices its rungs in the order they were written rather than the order
    they can still happen. A rung that can no longer occur keeps its last traded
    price forever — nothing re-prices an impossibility to zero — so the highest
    number on the ladder is routinely a date that is already gone, and it
    becomes the row's headline AND its `prob`.

    Measured on production 2026-09-07, `/api/politics` served five date-bounded
    ladders and two of them headlined an expired rung:

        "When will Nick Adams be confirmed as Ambassador of Malaysia?"
            Before Apr 1, 2026   3.0   ← headline, five months gone
            Before Jul 1, 2026   1.5     also gone
            Before Jan 1, 2027   0.9     the only rung that can still happen
        "Will Trump pull CBP from a sanctuary city airport?"
            Before Sep 1, 2026   2.0   ← headline, six days gone
            Before Aug 1, 2026   2.0
            Before Jan 1, 2027   1.0     the only rung that can still happen

    🔴 THE MARKET-LEVEL CHECK CANNOT CATCH THIS, which is why nothing did.
    `should_exclude_from_featured` reads the market's TITLE, and these titles
    carry no date at all — "When will Nick Adams be confirmed" is a perfectly
    current question. The date lives in the OUTCOME label, one level down.

    🔴 #9109 — DROPPED, NO LONGER MERELY DEMOTED. This used to sort an expired
    rung below every live one and let the three-slot cap decide, on the reason
    that "its price is real history". #7784 later made `/futures/{id}` — the
    page this card opens — DROP the same rungs through the same helper, so the
    two surfaces answered "which rungs are real" differently: measured
    2026-09-27, 11 of the 16 date ladders on `/api/politics` filled their spare
    slots with dead rungs ("Nick Adams … Yes 0.8% · Before Apr 1, 2026 3%")
    that the page behind them no longer shows. The card now shows what the page
    shows. Two things are unchanged: `outcome_count` still counts every rung,
    and a ladder whose rungs have ALL expired is left as it was rather than
    emptied (the page's own "never the whole board" rule).

    `expired_ladder_rungs` is IMPORTED, not re-derived. It already carries the
    parsing this needs and the two judgements that make it safe: a year-less
    rung more than `_BARE_DATE_LOOKBACK_DAYS` past reads as NEXT year's and is
    treated as live ("Before February" on this page today — whose stale PRICE
    is withheld separately since #10079), and a past-dated
    rung at or above `EXPIRED_RUNG_MAX_PROBABILITY` is the ladder's ANSWER
    rather than a ghost and keeps its place. Unparseable ⇒ live, in every arm.

    `now` is a REQUIRED keyword argument (gotcha #44): the answer changes with
    the clock, so the caller states its anchor and a guard can sweep a year of
    them instead of asserting whatever today happens to be.
    """
    raw_outcomes = _clean_outcomes(market.outcomes)
    outcomes = [o for o in raw_outcomes if (o.name or "").strip()]
    has_blank_outcome = len(outcomes) < len(raw_outcomes)
    if not outcomes:
        return None
    # #6235 — A MARKET NOBODY HAS PRICED IS NOT A MARKET AT 0%.
    #
    # This is #2950's refusal, ported from `economics._market_row`, whose
    # docstring states the rule it turns on: a priced zero is DATA (the market
    # says no); a NULL is the ABSENCE of data, and only the second is grounds
    # for refusing the row. That fix landed in the sibling route alone — its
    # note records that `politics.py` and `entertainment.py` "already refuse on
    # their third line", which is the two lines above: they refuse a market with
    # NO OUTCOMES, never one whose outcomes carry no price. So the half of the
    # class that lives one level down stayed open here for the whole of #2950's
    # life: three `float(... or 0)` reads folded every rung to 0.0 and the row
    # headlined a confident `0%`.
    #
    # Those three reads are GONE as of #6255 (below), which carries the same
    # rule into the ladder itself. This refusal is still load-bearing and is not
    # subsumed by it — it is what makes `priced` provably non-empty.
    #
    # Measured on production 2026-09-14, the same minute, across the three
    # dashboards that share this row shape — the already-fixed sibling is the
    # control: `/api/economics` **0 of 55** zero-probability rows,
    # `/api/politics` **32 of 68**, `/api/entertainment` **20 of 112**. On
    # `/politics` the Congressional section was 10 of 10 and RELATED MARKETS
    # six of six, each printing a real question over `0%`.
    #
    # ⚠️ THE ZEROS ARE NOT A BACKFILL HOLE, so withdrawing the card deletes no
    # alarm: of the 424 open markets in these categories with no priced outcome,
    # **420 have never held a single `futures_odds_snapshots` row**. There is no
    # price to recover and none is being hidden — the market has simply never
    # traded. `outcome_count` is unaffected; a market that gets its first price
    # returns on the next build.
    if not any(o.current_probability is not None for o in outcomes):
        return None
    # #6255 — A RUNG WE HOLD NO PRICE FOR IS NOT A RUNG AT 0%.
    #
    # The refusal above is the same rule ONE LEVEL UP: a market nobody has
    # priced is withdrawn rather than printed at 0%. It never reached inside a
    # ladder that IS traded, so a real leader could stand over rungs whose
    # `0%` was a NULL folded by `float(... or 0)` — indistinguishable on screen
    # from a rung the market has priced at zero, which is DATA (#2950).
    #
    # Measured on the SERVED payload 2026-09-17 14:40Z, classifying every
    # rung against `futures_outcomes` rather than trusting the `0.0`:
    # 16 of the 177 rows these two dashboards serve carried a `0.0` rung;
    # **13 were NULLs** and 3 were priced zeros. The 13 are 11 `* Election
    # Winner` ladders here plus `Harry Potter … Rotten Tomatoes` and
    # `Ligue 1: Team Points` on the sibling. Photographed at 390px the same
    # day: `Democrat 98% · Republican 2% · Other 0%` on Massachusetts and
    # Oregon, and `Republican Party 98% · Democratic Party 0.8% · E 0%` on
    # MI-02 — a bare letter with a fabricated zero beside it.
    #
    # The 3 priced zeros are untouched, and `When will Nick Adams be
    # confirmed…` — whose `Yes` leg is a real zero and whose row therefore
    # still HEADLINES 0% — is the control that proves this reads the column
    # and not the rendered number.
    #
    # This rule is about UNPRICED rungs; EXPIRED rungs are the next one down
    # (#3758, dropped since #9109 — see the docstring). The two compose.
    #
    # FILTERED BEFORE THE SLICE, NOT AFTER, and that is not cosmetic: the key
    # is `(expired, -prob)` with `or 0`, so an UNPRICED LIVE rung outranks an
    # expired PRICED one. Filtering first lets a real price take the slot that
    # a NULL would otherwise have spent. `outcome_count` below still reads the
    # full `outcomes` list, so the ladder's arity does not move.
    #
    # #10079 — AND A RUNG ITS BOARD STOPPED OBSERVING IS NOT PRICED EITHER.
    # `expired_ladder_rungs` deliberately spares a year-less rung more than
    # `_BARE_DATE_LOOKBACK_DAYS` past (see the docstring), so on 2026-10-01 the
    # Walz card printed "Before February 1%" — Kalshi `…-TWAL-26FEB01`, a Feb 1
    # 2026 deadline, last written 2026-04-13 while its siblings were written
    # that morning. `/api/futures/108678` serves that leg as `probability: null`
    # through `stale_observation_keys` (#7537), the same rule read here over the
    # same `(id, last_updated)` pairs: relative to the board's newest stamp,
    # never the clock, so our own outage withholds nothing. Open boards only,
    # as on the page; the query above is open-only, so the default is "open".
    if getattr(market, "status", "open") == "open":
        unobserved = stale_observation_keys(
            (o.id, getattr(o, "last_updated", None)) for o in outcomes
        )
    else:
        unobserved = set()

    def _rung_settled_loser(o) -> bool:
        return (
            leg_is_graded(
                getattr(o, "is_winner", None),
                getattr(o, "resolution_source", None),
            )
            and getattr(o, "is_winner", None) is not True
        )

    priced = [
        o
        for o in outcomes
        if o.current_probability is not None
        and o.id not in unobserved
        and not _rung_settled_loser(o)
    ]
    # The newest leg is never stale, but it may be the unpriced one: nothing
    # the page prices is left to serve, and a card is withdrawn rather than
    # headlining a number its page refuses (#8083's rule on /entertainment).
    if not priced:
        return None
    expired = expired_ladder_rungs(
        # #7784: the stamp rides along with the price. The exemption this
        # docstring names — a past-dated rung at or above
        # `EXPIRED_RUNG_MAX_PROBABILITY` is the ladder's ANSWER — needs the price
        # to have been observed at or after the rung's own deadline, and on a
        # board that stopped repricing it never was. A rung with no stamp keeps
        # the place it has today — which is also why the read is a `getattr`
        # with a default: a carrier without the column degrades to NO EVIDENCE,
        # never to an exception that empties the row (gotcha #42).
        # CERT-3236: and the GRADE rides with the stamp, for the same reason and
        # read the same defensive way. A cumulative "Before …" rung settles YES
        # early and is never touched again, so the stamp test alone would drop a
        # declared winner from this page's three-row summary.
        # #9109 follow-up: over EVERY outcome, priced or not — the page's own
        # population. The helper's twin arm reads the whole list, so which rungs
        # go in is load-bearing, and the "+N more" count below needs the page's
        # answer, not a priced-only one.
        [
            (
                o.name,
                (
                    None
                    if o.current_probability is None
                    else float(o.current_probability)
                ),
                getattr(o, "last_updated", None),
                getattr(o, "is_winner", None),
            )
            for o in outcomes
        ],
        now,
    )
    # #9109: drop, the way `futures.py` does for the page this card opens — by
    # NAME, and never the whole board. The page's query is open markets only,
    # so the page's `status == "open"` gate is already true here.
    live = [o for o in priced if o.name not in expired]
    # #10079 — "never the whole board" below means a ladder whose rungs have ALL
    # passed keeps them; it does not license a passed rung standing in for live
    # ones the page withholds. Measured 2026-10-01: `Natalie Harp White House
    # departure announced?` (59693666) holds four live rungs last written
    # 2026-09-10 beside a settled `Before Sep 1, 2026` written that day, so the
    # page prices none of the four, and without this the card headlined
    # "Before Sep 1, 2026 0%". Nothing live the page prices ⇒ no card.
    if not live and unobserved and any(
        o.current_probability is not None and o.name not in expired
        for o in outcomes
    ):
        return None
    ranked = sorted(
        live or priced,
        key=lambda o: (o.name in expired, -float(o.current_probability)),
    )
    top = ranked
    top_outcomes = [
        {
            "name": o.name,
            "prob": float(o.current_probability) * 100,
        }
        for o in top
    ]

    # Normalize independent binary market probabilities (BR36 fix)
    # When markets like "Will X win?" are displayed as a ranked list,
    # probabilities from independent contracts can sum well over 100%.
    #
    # #9474 — ONLY A FIELD WITH ONE WINNER IS SHRUNK TO 100. The helper's own
    # docstring says so and this call ignored it: a pick-several market's legs
    # can ALL be true, so their sum carries no over-round to remove. Measured
    # 2026-09-28 22:10Z, `What cases will the Supreme Court agree to hear`
    # (56775624, `mutually_exclusive = false`) printed Bird v. Iowa 35 / DOGE 32
    # / Norfolk 32 over stored 39 / 36 / 36 — the page behind the card prints
    # the stored three. `None` keeps today's behaviour (the column defaults
    # True; the chamber-control reader below makes the same call).
    mutually_exclusive = getattr(market, "mutually_exclusive", None)
    from app.utils.outcome_display import normalize_display_probs

    normalized = [{**o, "probability": o["prob"] / 100} for o in top_outcomes]
    raw_mass = sum(float(o["probability"]) for o in normalized)
    if (
        mutually_exclusive is True
        and not has_blank_outcome
        and raw_mass + 1e-9 >= SPECIALTY_FIELD_MASS_MIN
    ):
        normalize_display_probs(
            normalized,
            mutually_exclusive=True,
            field_complete=len(ranked) == len(outcomes),
            question=market.name,
        )
    shown = (
        ladder_rows_from_the_median(
            normalized, question=market.name, probability=lambda o: o["probability"]
        )
        if from_the_middle
        else []
    ) or normalized
    top_outcomes = _order_numeric_top_outcomes([
        {"name": o["name"], "prob": round(o["probability"] * 100, 6),
         **({"rendered_percent": o["rendered_percent"]} if "rendered_percent" in o else {})}
        for o in shown[:3]
    ])

    # #9109 follow-up — "+N MORE" COUNTS WHAT THE PAGE SHOWS, NOT THE LADDER.
    # The card's badge was `outcome_count - 3`: every rung the ladder ever had,
    # less three rows. Since #7784 the page behind the card drops the passed
    # rungs, and since #9109 the card can show fewer than three, so the badge
    # promised rows the page does not have: measured 2026-09-27 12:25Z, 15 of
    # the 25 badged cards on `/api/politics` over-counted — "When will the
    # Senate vote on the SAVE America Act?" read "+9 more" over two rows, and
    # `/api/futures/5466697` shows those same two; "Kash Patel out as FBI
    # Director?" read "+5 more" over the three rows its page shows. The count
    # is the page's membership — `expired` is read over every outcome, above —
    # and never the whole board. `outcome_count` keeps its meaning; its other
    # readers gate on arity, not on what is shown.
    page_rungs = [
        o for o in outcomes if o.name not in expired and not _rung_settled_loser(o)
    ] or outcomes

    return {
        "q": futures_reader_name(market),
        # #6255 — the `if top_outcomes else 0` sentinel is REMOVED, not kept as
        # insurance. `priced` is non-empty by the refusal above, so this list
        # cannot be empty, and #2950's own note in `economics._market_row` rules
        # the idiom for exactly this shape: "the sentinel is removed rather than
        # guarded … so no initialiser survives that could be mistaken for a
        # measurement." A `0` returned here would be the very thing this ship
        # exists to stop printing.
        "prob": top_outcomes[0]["prob"],
        "src": _source(market) or None,
        "market_id": market.id,
        "top_outcomes": top_outcomes,
        # Every rung, priced or not — the filter above drops rungs from the
        # SLICE, never from the ladder's arity.
        "outcome_count": len(raw_outcomes),
        # The rungs `/futures/{id}` shows that this card does not.
        "more_count": max(0, len(page_rungs) - len(top_outcomes)),
        # #9474: `false` = the legs can all be true (a deadline or threshold
        # ladder, a pick-several list), so the card names no "Leader".
        "mutually_exclusive": mutually_exclusive,
    }


def _is_open_from_the_middle(market: FuturesMarket, now: datetime) -> bool:
    """May this ladder be featured although its easiest rung is over 98%? (#6704)

    The gate read a ladder by its largest number, and that is its easiest rung: a
    near-certainty for any ladder that starts low enough to be worth listing. So
    ask the gate about the number the card will lead with. A ladder with every
    rung over 98%, or one that drops from there to under 50%, still has a card
    that leads with a decided number, and stays out.
    """
    if not ladder_outcomes_from_the_median(
        _clean_outcomes(market.outcomes), market.name
    ):
        return False
    row = _market_row(market, now=now, from_the_middle=True)
    return row is not None and not should_exclude_from_featured(
        market.name, market.llm_sport_category, market.status, row["prob"] / 100, now
    )


_BUCKET_LABEL_RE = re.compile(
    r"^\d+[\-–]\d+%?$|^(?:over|under)\s+\d|^(?:yes|no)$",
    re.I,
)

_NON_US_RE = re.compile(
    r"\b(?:french|france|uk\b|british|canada|canadian|german|germany|brazil|brazilian|"
    r"mexico|mexican|australia|australian|india|indian|japan|japanese|"
    r"colombia|colombian|chile|chilean|argentina|argentin|nigeria|nigerian|"
    r"south\s*africa|turkey|turkish|poland|polish|ukraine|ukrainian|"
    r"israel|israeli|iran|iranian|taiwan|taiwanese|philippines|filipino|"
    r"indonesia|indonesian|egypt|egyptian|south\s*korea|korean|"
    r"italy|italian|spain|spanish|netherlands|dutch|"
    r"eu\b|european|mélenchon|macron|starmer|trudeau|"
    r"modi|scholz|lula|amlo|meloni|milei|petro|boric)\b",
    re.I,
)


# ---------------------------------------------------------------------------
# Ranking: the open questions first (#7251)
# ---------------------------------------------------------------------------


def _decidedness(row: dict) -> float:
    """How settled this question is, 0.0 (wide open) to 1.0 (a foregone conclusion).

    DISTANCE FROM 50 IS ONLY THE BINARY ANSWER, and this page is barely binary
    at all — `/politics` is mostly multi-candidate "Winner" ladders. Every 98%
    card in #7251's shopped Gubernatorial table is a THREE-outcome market, and
    a key written as `abs(prob - 50)` mismodels those in both directions:

    * it cannot see that a 3-way at 97.9% is as settled as a binary at 97.9%
      (it scores 47.9 against 47.9 — right by accident, for the wrong reason,
      and wrong the moment the arity changes);
    * it buries a flat field. A five-way whose leader sits at 2.1% is a
      perfectly open race and scores 47.9 — LAST — which is #7251's own SCOTUS
      complaint reproduced by its cure.

    So the two shapes are scored separately and normalised onto one 0..1 scale
    so a single `sort` can compare them:

    * `outcome_count <= 2` — a one-sided Kalshi "Yes" contract or a true
      binary. BOTH tails are settled: 2% means "almost certainly no" just as
      98% means "almost certainly yes". Decidedness is distance from 50. This
      is what demotes the `<5` tail that the `prob > 95` guard above never
      covered, WITHOUT widening that guard into a deletion (see
      `_by_uncertainty`).
    * `outcome_count > 2` — only the HIGH end is settled. The floor is a flat
      field (`100/n`), not zero, so the leader's lead is measured from there:
      a flat 15-way and a flat 3-way both score 0.0, and a 3-way at 97.9%
      scores 0.97 exactly like a binary at 97.9%.

    Ported unchanged in behaviour from `entertainment._decidedness` (#7278),
    which is the same defect on the sibling page; the two files keep their own
    copies because neither imports the other and a shared home for four lines
    of arithmetic would be the only coupling between them.
    """
    prob = row["prob"]
    if row.get("outcome_count", 2) <= 2:
        return abs(prob - 50) / 50.0
    flat = 100.0 / row["outcome_count"]
    # Clamped because a leader BELOW the flat baseline (a field even wider than
    # its arity suggests, or a stale rung) is not "negatively decided" — it is
    # simply as open as a question gets.
    return max(0.0, min(1.0, (prob - flat) / (100.0 - flat)))


# Measured on the 54 served `/politics` rows that carry a volume, 2026-09-19
# 18:11–18:20Z: min 4 · p10 200 · p25 2,322 · p50 11,029 · p75 23,344 · max
# 2.6M. The eight thinnest are 4, 5, 9, 127, 146, 200, 269, 395 — and NOTHING
# SITS BETWEEN 9 AND 127. Every floor in [10, 127) yields the identical
# partition, so this threshold is a gap in the data rather than a tuned
# parameter and nobody has to defend it to the digit. It stops being safe only
# above ~395, which is the volume of the one market this issue is named after.
_THINLY_TRADED_VOLUME = 100


def _never_really_traded(market: FuturesMarket) -> bool:
    """Has this market ever actually traded? Unknown counts as yes.

    Ranking by uncertainty alone promotes degenerate rows: flipping SCOTUS
    most-open-first puts a market with **4 contracts** of lifetime volume above
    one with 11,031. So the thinnest rows are sunk beneath the traded ones.

    A NULL FAILS OPEN, and this file has already ruled why. Coverage over the
    60 served rows is `volume` 54/60, `liquidity` 30/60, `open_interest` 23/60,
    `volume_24h` 18/60 — so `volume` is the only column that can carry a floor
    at all, and reading its 6 NULLs as zero would sink California AG, North
    Dakota SoS, Alabama AG, the Italy referendum, Maine HD-94 and a Thailand
    row on no evidence. `_market_row`'s own #6235/#2950 note governs:
    "a priced zero is DATA (the market says no); a NULL is the ABSENCE of data,
    and only the second is grounds for refusing the row."

    `volume` is LIFETIME, not current, on purpose. This is a "has this thing
    ever really traded" gate that suppresses degenerate rows; it is deliberately
    NOT a liquidity ranking, and it must not become one — ordering by liquidity
    would re-introduce a different version of the defect #7251 is about.
    """
    # `getattr`, not `market.volume`, and for the SAME reason the NULL fails
    # open rather than a defensive one: an absent attribute is the absence of
    # data too, and refusing a row over it would be the exact mistake the
    # paragraph above forbids. `FuturesMarket.volume` is a real column, so the
    # default is unreachable in production —
    # `test_the_volume_column_the_floor_reads_still_exists` is what keeps that
    # true, so this can never quietly degrade into "no row is ever thin".
    volume = getattr(market, "volume", None)
    if volume is None:
        return False
    return volume < _THINLY_TRADED_VOLUME


def _last_priced_before_the_venue_forgets(
    market: FuturesMarket, now: datetime
) -> bool:
    """Is this market's FRESHEST price older than Kalshi keeps a closed book?

    #9330. The specimen is "Texas Senate primary: which counties will Paxton
    win?" (`KXPAXTONPRIMARYCOUNTIES-26`), a March 2026 primary that /politics
    still printed on 2026-09-28 as a live card — "LEADER Harris 6%" — off eight
    legs last written 2026-03-20, 191 days earlier. Nothing else on the page
    could see it: `status` is `'open'` (gotcha #33), `resolution_date` is the
    one-year backstop (2027-03-03), no leg is graded, and no venue-settled stamp
    was ever written, because by the time anything looked Kalshi had purged the
    markets — the event still answers, with `markets: []`.

    A price that old is not a quote whatever the venue now holds, and past
    :data:`PROVABLY_PURGED_AGE_DAYS` it cannot even be checked against the
    venue's history. So the page stops printing it. Measured on the served bank
    (`updated_at` 2026-09-28 07:25Z): this removes 1 of 68 cards, the specimen;
    the next oldest was priced 2 days ago.

    The FRESHEST leg decides, not the stalest — one leg written this week means
    the market is being priced. A market with no stamp on any leg is NO
    EVIDENCE and stays, the same way `_never_really_traded` reads a NULL.
    """
    stamps = [
        o.last_updated
        for o in (getattr(market, "outcomes", None) or [])
        if getattr(o, "last_updated", None) is not None
    ]
    if not stamps:
        return False
    freshest = max(
        s if s.tzinfo is not None else s.replace(tzinfo=timezone.utc)
        for s in stamps
    )
    return freshest < now - timedelta(days=PROVABLY_PURGED_AGE_DAYS)


_MIDTERMS_2026_PASSED_UTC = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)
_MIDTERMS_TITLE_RE = re.compile(r"\bmidterms?\b", re.I)
_NOV03_2026_TICKER_RE = re.compile(r"-26NOV03(?:-|$)", re.I)
_CYCLE_2026_TICKER_RE = re.compile(r"-(?:2026|26)(?:[A-Z]{3}\d{0,2})?(?:-|$)", re.I)


def _finished_midterms_market(market: FuturesMarket, now: datetime) -> bool:
    """Retire 2026 Midterms forecasts after Election Day, without grading them.

    #12093 Defect 2: `market_reads_settled` intentionally spares markets with
    `mutually_exclusive = False` unless every leg is graded, so cumulative and
    pick-several 2026 midterms contracts ("How many Senate seats will
    Independents win in the Midterms?", "Which Senate races will be within 1
    point?", "How many Senate seats will Republicans win in the Midterms?",
    "Number of Republican governors after the midterms?") survive as live open
    section cards after the November 3, 2026 election has finished — even when
    11 of 13 rungs are already graded `api_settlement` losers.
    """
    # Exclusive fields also expire as forecasts. KXHOUSEPOPVSGB-26NOV03
    # remained on the live shelf because only pick-several markets reached here.
    name = market.name or ""
    ext_id = getattr(market, "external_id", None) or ""
    title_years = [int(m.group(1)) for m in re.finditer(r"\b(20\d\d)\b", name)]
    if any(y != 2026 for y in title_years):
        return False
    res_date = getattr(market, "resolution_date", None)
    if res_date is not None and getattr(res_date, "year", None) not in (2026, 2027):
        return False
    outcomes = getattr(market, "outcomes", None) or []
    has_graded_leg = any(
        leg_is_graded(
            getattr(o, "is_winner", None),
            getattr(o, "resolution_source", None),
        )
        for o in outcomes
    )
    has_2026_evidence = bool(
        2026 in title_years
        or _NOV03_2026_TICKER_RE.search(ext_id)
        or _CYCLE_2026_TICKER_RE.search(ext_id)
        or (res_date is not None and getattr(res_date, "year", None) in (2026, 2027))
        or has_graded_leg
    )
    if not has_2026_evidence:
        return False
    if not (_MIDTERMS_TITLE_RE.search(name) or _NOV03_2026_TICKER_RE.search(ext_id)):
        return False
    if has_graded_leg:
        return True
    return now >= _MIDTERMS_2026_PASSED_UTC


def _by_uncertainty(row: dict, market: FuturesMarket) -> tuple[int, float]:
    """Sort key for every `/politics` section: the open questions first.

    Replaces `-abs(row["prob"] - 50)` (#7251), which was most-DECIDED-first and
    put 45 of the page's 60 cards — every one of them >95% or <5% — above the
    questions still worth reading. On SCOTUS it ranked the single genuinely
    open market, at 18.5%, LAST of ten.

    ASCENDING, and lexicographic: a row that never really traded sits below one
    that did, and within each group the most open question leads.

    ⚠️  THE FLOOR DEMOTES, IT DOES NOT DELETE, and that is a deliberate
    departure from the fix #7251 proposed. Dropping thin rows would shrink a
    section, and a section on this page can be ~entirely decided — the
    Gubernatorial wall is ten of ten — so a deleting floor could render a
    section blank, a state the page has never drawn. Demotion degrades
    gracefully: the slice at each call site drops the sunk rows only when
    better ones exist to take their place. The same reasoning is why the
    `outcome_count <= 2 and prob > 95` guard above is NOT widened to cover the
    `<5` tail or multi-outcome rows: `_decidedness` already demotes both, and
    ranking is the non-destructive way to say the same thing.

    THE KEY IS A SELECTOR, NOT JUST AN ORDER. Both call sites slice after
    sorting (`[:limit]`, `side_markets[:8]`) out of pools far larger than the
    cap, so the old key did not merely bury the open questions — it dropped
    them from the payload.

    The honest cost of the lexicographic form: a section whose only open
    question is also its only thin market will still lead with decided rows.
    That is the trade 627's floor read asked for — a 4-contract market is noise
    before it is a question — and it is why the floor is a gap in the
    distribution rather than a number tuned to promote anything.
    """
    return (1 if _never_really_traded(market) else 0, _decidedness(row))


# #9448 — ONE RACE, ONE CARD. Kalshi and Polymarket both list Georgia's
# down-ballot races, and `build_section` sliced the sorted pool with nothing
# folding a venue's market into its twin, so the governor section served each
# race twice (19:25Z 2026-09-28: six of its ten cards were three races, and the
# Secretary of State pair led with opposite candidates — Tim Fleming (R) 50% on
# one card, Penny Brown Reynolds 51% on the other).
#
# 🔴 THE TITLE ALONE IS NOT ENOUGH. `is_same_question` pairs all three twins,
# and it ALSO pairs "Georgia Governor winner?" with "Georgia Lieutenant
# Governor winner?" (near-match containment passes), which are two races. A
# deduper that over-pairs deletes a card the reader wanted, so a twin must also
# price the same candidates. Polymarket tags its candidates with a party
# (`Greg Dolezal (R)`) and Kalshi does not, so the tag is stripped. The governor
# and lieutenant-governor races share no candidate and are refused.
#
# 🔴 AND THE CANDIDATES MUST BE EVIDENCE. A binary question's outcomes are
# "Yes" (or "Yes"/"No") on both venues, so equal sets prove nothing and the
# fold would rest on the title alone — the over-pairing guard above, gone.
# A twin therefore names at least two candidates that are not Yes/No. That is
# every race this fold exists for; a binary pair stays two rows, as it was, and
# the cross-source spotlight keeps featuring what the sections render
# (tests/integration/test_route_category_spotlight_featured_gate_uxp194.py).
#
# The pair keeps the card that sorts first. The venues' volumes are in
# different units (Kalshi contracts, Polymarket dollars), so "the more traded
# one" is not a comparison this page can make; the section's own selector is.
_PARTY_TAG_RE = re.compile(r"\s*\((?:R|D|I)\)\s*$", re.I)
_NOT_CANDIDATES = frozenset({"yes", "no"})

# #12336. These venues cover the same 2027 Kentucky general election, but
# Kalshi settles on inauguration and Polymarket on the election winner. This
# register folds their presentation only. It grants no twin or blend licence.
_KENTUCKY_2027_RACE = {
    112821: ("kalshi", "GOVPARTYKY-27", "Kentucky governor winner? (2027)"),
    58335990: ("polymarket", "798143", "Kentucky Governor Election Winner (2027)"),
}
# Fixed presentation choice. This contract names the election winner directly.
_KENTUCKY_2027_PRIMARY_ID = 58335990


def _same_registered_race(a: FuturesMarket, b: FuturesMarket) -> bool:
    if {a.id, b.id} != set(_KENTUCKY_2027_RACE):
        return False
    for market in (a, b):
        identity = (_source(market), getattr(market, "external_id", None), market.name)
        if identity != _KENTUCKY_2027_RACE[market.id]:
            return False
        if getattr(market, "mutually_exclusive", None) is not True:
            return False
        if {outcome_key(o.name) for o in _clean_outcomes(market.outcomes)} != {
            "democratic", "republican",
        }:
            return False
    return True


def _candidate_key(market: FuturesMarket) -> frozenset[str]:
    return frozenset(
        _PARTY_TAG_RE.sub("", o.name or "").strip().casefold()
        for o in _clean_outcomes(market.outcomes)
    )


def _is_venue_twin(a: FuturesMarket, b: FuturesMarket) -> bool:
    if _source(a) == _source(b):
        return False
    candidates = _candidate_key(a) - _NOT_CANDIDATES
    if len(candidates) < 2 or candidates != _candidate_key(b) - _NOT_CANDIDATES:
        return False
    return is_same_question(a.name, b.name)


def _take_without_venue_twins(
    pairs: list[tuple[dict, FuturesMarket]], limit: int
) -> list[dict]:
    """The first `limit` rows of an already-sorted section, one card per race.

    Compares each candidate only with the rows already kept (at most `limit`),
    never pool-wide: the Other pool is ~4,000 rows, and a pairwise pass over it
    would cost seconds of title comparisons. A folded twin's slot backfills from
    the same sorted pool. The declared Kentucky near-twin uses a fixed source
    at the pair's first ranked slot, including when that source ranks past the cap.
    """
    race_pairs = {
        market.id: (row, market)
        for row, market in pairs
        if market.id in _KENTUCKY_2027_RACE
    }
    preferred_race = None
    if set(race_pairs) == set(_KENTUCKY_2027_RACE) and _same_registered_race(
        race_pairs[112821][1], race_pairs[_KENTUCKY_2027_PRIMARY_ID][1]
    ):
        preferred_race = race_pairs[_KENTUCKY_2027_PRIMARY_ID]
    kept: list[tuple[dict, FuturesMarket]] = []
    for row, market in pairs:
        if len(kept) >= limit:
            break
        if preferred_race is not None and market.id in _KENTUCKY_2027_RACE:
            if any(other.id == _KENTUCKY_2027_PRIMARY_ID for _, other in kept):
                continue
            row, market = preferred_race
        if any(_is_venue_twin(market, other) for _, other in kept):
            continue
        kept.append((row, market))
    return [row for row, _ in kept]


def _is_headline_market(name_lower: str) -> bool:
    if _NON_US_RE.search(name_lower):
        return False
    return bool(
        re.search(
            r"\b(?:who\s+win|next\s+president|presidential\s+election|"
            r"win\s+the\s+(?:2028|2032)\s+president|"
            r"president\s+of\s+the\s+united\s+states|"
            r"(?:republican|gop|democratic?)\s+(?:presidential\s+)?nomin)",
            name_lower,
        )
        or ("2028" in name_lower and "president" in name_lower
            and "vp" not in name_lower and "vice" not in name_lower)
    )


# A headline market answers "who wins this ONE contest", so its outcomes
# partition that contest: they are mutually exclusive and their prices sum to
# ~100%. "Who will announce a run" is a rack of INDEPENDENT binaries that
# happens to be titled like a race, and its prices sum to many times that. The
# title cannot tell the two apart — the prices can, and they do it without any
# ground truth (the market refutes itself).
#
# #5541 is what merging the two looks like. The Polymarket slot was held by
# "Who will announce Presidential run before 2028?" — 73 legs summing to
# 2,274.6% — while the real partner, "Democratic Presidential Nominee 2028"
# (46 clean legs, 90.0%), lost the outcome-count tiebreak 73-46 because 82 of
# its 128 rows are `Person XX` placeholders that `clean_outcomes` strips. Every
# downstream symptom followed from that one substitution: Vance, Cruz and
# DeSantis entered a *Democratic* nomination race by name; the >105% guard
# below rescaled every served number (Ossoff 16.5% -> 9.7%); and `change_7d`
# subtracted an announce-a-run price from a nomination price to tell readers
# "Pete Buttigieg, up 80.7 points" beside a probability of 5%.
#
# Measured on production 2026-09-12 across all 186 markets that reach this
# predicate with >=3 clean outcomes: 182 survive the bound and 4 are refused,
# and the two groups do not overlap or even come close. The highest-summing
# genuine field is "GA-13 Democratic nominee?" at 124.1% (the highest
# presidential one is "Navajo Nation presidential election winner?", 118.0%);
# the lowest-summing rack is "Who will Trump endorse first in the 2028 US
# presidential election?" at 301.4%. The bound sits in that empty gap — 1.2x
# above the noisiest real field, 2.0x below the mildest rack — so it is a
# separation the data already drew, not a constant tuned to a fixture.
_MAX_FIELD_SUM_PCT = 150.0


def _is_single_winner_field(outcomes: list) -> bool:
    """Do these outcomes partition ONE contest, or are they independent bets?"""
    total = sum(float(o.current_probability or 0) for o in outcomes)
    return total * 100 <= _MAX_FIELD_SUM_PCT


# `_is_single_winner_field` asks whether a field partitions *a* contest. It
# cannot ask **which** contest, and that is the whole of #3838: two coherent
# fields can each partition a different race, and blending them is not a blend.
#
# Measured on production 2026-09-19, the three markets that reach the poly slot
# for the `presidential` theme, after `clean_outcomes` strips the `Person XX`
# placeholders:
#
#     id      name                                    clean  sum%   verdict
#     112897  Presidential Election Winner 2028          53  90.2   general
#     112895  Democratic Presidential Nominee 2028       52  95.2   dem_primary
#     108445  2028 Democratic presidential nominee       48  96.5   dem_primary (kalshi)
#
# Both poly fields clear the 150% bound comfortably, so the coherence gate
# cannot separate them — and the slot was decided by `len(outcomes)`, which the
# general election won **53 to 52**. One placeholder row. The card was therefore
# titled with Kalshi's Democratic primary and filled with the general-election
# field, which is how JD Vance came to lead the 2028 *Democratic* nomination at
# 21.1% with Rubio 5th and Trump on the same ladder.
#
# 🔴 THE MARGIN IS THE WARNING, NOT THE BUG. 53-52 is one outcome wide and both
# counts move whenever Polymarket fills in a placeholder name, so the slot flips
# between two different questions on its own. #3838 recorded the partner as
# `58335992` ("Who will announce Presidential run before 2028?", 2063.6% — the
# rack #5541 bounded out); by the time it was re-shopped the partner was
# `112897`. Same card, same title, three different questions over its life. A
# size tiebreak between markets that were never established to ask the same
# thing is a coin flip with a stable-looking result.
#
# So the contest is read off the title and pairing REQUIRES agreement. The keys
# are deliberately coarse — a party primary is not the general election, and
# that is the only distinction this needs to make.
_CONTEST_PARTY_NOMINEE_RE = re.compile(
    r"\b(?:democratic|democrat|republican|gop)\b", re.I
)
_CONTEST_NOMINEE_RE = re.compile(r"\bnomin", re.I)
_CONTEST_GENERAL_RE = re.compile(
    r"\b(?:who\s+win|next\s+president|presidential\s+election|election\s+winner|"
    r"win\s+the\s+(?:2028|2032)\s+president|president\s+of\s+the\s+united\s+states)",
    re.I,
)


def _contest_key(name_lower: str) -> str:
    """Which race does this headline settle? Two headlines pair only if equal.

    `dem_primary` / `gop_primary` / `general`, or `other` when the title names a
    presidential contest this does not recognise. `other` pairs only with
    `other`, which preserves the previous behaviour for titles outside the three
    named races rather than silently widening or narrowing them.
    """
    if _CONTEST_NOMINEE_RE.search(name_lower):
        party = _CONTEST_PARTY_NOMINEE_RE.search(name_lower)
        if party:
            token = party.group(0).lower()
            return "gop_primary" if token in ("republican", "gop") else "dem_primary"
    if _CONTEST_GENERAL_RE.search(name_lower):
        return "general"
    return "other"


# ---------------------------------------------------------------------------
# Presidential — merge candidates across Kalshi + Polymarket
# ---------------------------------------------------------------------------

def _build_presidential(
    pres_markets: list[FuturesMarket],
    *,
    now: datetime,
) -> tuple[dict, dict[int, str]]:
    """Returns (response_dict, outcome_id_to_candidate_key)."""
    kalshi_headline = None
    poly_headline = None
    # Rows PAIRED WITH THEIR MARKET, for the same reason as `build_section`:
    # `_by_uncertainty`'s volume floor reads a column the served row does not
    # carry, and `volume` is an internal signal that stays out of the payload.
    # Unpaired back to plain rows at the `side_markets` key below (#7251).
    side_markets: list[tuple[dict, FuturesMarket]] = []
    # Every market that could headline, kept with the contest it settles so the
    # pairing can be decided across sources instead of one market at a time.
    contenders: list[dict] = []

    for m in pres_markets:
        name_lower = (m.name or "").lower()
        outcomes = _clean_outcomes(m.outcomes)
        outcomes = sorted(
            outcomes,
            key=lambda o: float(o.current_probability or 0),
            reverse=True,
        )

        if (
            _is_headline_market(name_lower)
            and len(outcomes) >= 3
            and _is_single_winner_field(outcomes)
        ):
            src = _source(m)
            if src in ("kalshi", "polymarket"):
                contenders.append({
                    "src": src,
                    "contest": (
                        "inauguration"
                        if src == "kalshi" and m.id == PRESIDENTIAL_INAUGURATION_2029_ID
                        else _contest_key(name_lower)
                    ),
                    "market": m,
                    "entry": {
                        "market_id": m.id,
                        "q": futures_reader_name(m),
                        "outcomes": outcomes,
                        "market": m,
                    },
                })
                continue
        row = _market_row(m, now=now, from_the_middle=True)
        if row and not (row["outcome_count"] <= 2 and row["prob"] > 95):
            side_markets.append((row, m))

    def _largest(src: str, contest: str | None) -> dict | None:
        pool = [
            c for c in contenders
            if c["src"] == src and (contest is None or c["contest"] == contest)
        ]
        if not pool:
            return None
        return max(pool, key=lambda c: len(c["entry"]["outcomes"]))

    # The two registered boards answer different events. When both are present,
    # their roles must survive a wider nomination field and the side-row cap.
    election_call = next(
        (c for c in contenders if c["src"] == "polymarket"
         and c["market"].id == PRESIDENTIAL_ELECTION_CALL_2028_ID),
        None,
    )
    election_pair = election_call is not None and any(
        c["contest"] == "inauguration" for c in contenders
    )
    if election_pair:
        best_kalshi, best_poly = None, election_call
    else:
        best_kalshi = _largest("kalshi", None)
        best_poly = _largest(
            "polymarket", best_kalshi["contest"] if best_kalshi is not None else None
        )

    chosen = [c for c in (best_kalshi, best_poly) if c]
    chosen_ids = {id(c) for c in chosen}
    for c in chosen:
        if c["src"] == "kalshi":
            kalshi_headline = c["entry"]
        else:
            poly_headline = c["entry"]

    # A contender that did not take the slot used to be dropped on the floor, so
    # the correct Democratic-nominee market (112895) was not merely unpaired —
    # it was absent from the page entirely. Demote, do not discard.
    for c in contenders:
        if id(c) in chosen_ids:
            continue
        row = _market_row(c["market"], now=now)
        if row and not (row["outcome_count"] <= 2 and row["prob"] > 95):
            side_markets.append((row, c["market"]))

    side_markets.sort(
        key=lambda rm: (
            election_pair and rm[1].id != PRESIDENTIAL_INAUGURATION_2029_ID,
            _by_uncertainty(*rm),
        )
    )

    # #7228: the contest is the party evidence for every name in its field. Both
    # chosen headlines settle the same race by construction (`best_poly` is
    # filtered by `best_kalshi`'s contest), so a single disagreeing key can only
    # mean the pairing changed shape — in which case claim nothing.
    chosen_contests = {c["contest"] for c in chosen}
    contest_party = (
        _CONTEST_PARTY.get(next(iter(chosen_contests)), "")
        if len(chosen_contests) == 1
        else ""
    )

    # Merge candidates by normalized name + build outcome_id → candidate map
    from app.utils.futures_source_merge import blend_probabilities
    from app.utils.graded_card import rendered_percent
    from app.utils.outcome_display import (
        display_probability_divisor,
        normalize_display_probs,
    )

    candidates_by_key: dict[str, dict] = {}
    raw_by_source: dict[str, dict[str, float]] = {"kalshi": {}, "polymarket": {}}
    outcome_id_map: dict[int, str] = {}
    headline_q = None
    # A stale or None leg clears field_complete (#12010), leaving an incomplete field un-normalized on purpose.
    field_complete = True
    venue_markets: list = []

    for src_key, src_name, headline in [
        ("kalshi", "kalshi", kalshi_headline),
        ("poly", "polymarket", poly_headline),
    ]:
        if not headline:
            continue
        if headline_q is None:
            headline_q = headline["q"]
        venue_market = headline.get("market")
        venue_markets.append(venue_market)
        venue_exclusive = getattr(venue_market, "mutually_exclusive", None) is True
        if getattr(venue_market, "status", "open") == "open":
            unobserved = stale_observation_keys(
                (o.id, getattr(o, "last_updated", None)) for o in headline["outcomes"]
            )
        else:
            unobserved = set()
        venue_rows: list[dict] = []
        venue_complete = True
        for o in headline["outcomes"]:
            name = (o.name or "").strip()
            if not name:
                venue_complete = False
                field_complete = False
                continue
            if _BUCKET_LABEL_RE.match(name):
                continue
            if o.current_probability is None or o.id in unobserved:
                venue_complete = False
                field_complete = False
                continue
            name_key = name.lower()
            raw_prob = float(o.current_probability)
            outcome_id_map[o.id] = name_key
            if name_key not in candidates_by_key:
                candidates_by_key[name_key] = {
                    "name": name,
                    "party": _detect_party(name, contest_party),
                    "kalshi": None,
                    "poly": None,
                }
            raw_by_source[src_name][name_key] = raw_prob
            venue_rows.append({"name": name, "key": name_key, "probability": raw_prob})

        venue_raw_mass = sum(float(r["probability"]) for r in venue_rows)
        venue_divisor = (
            display_probability_divisor(
                venue_rows,
                mutually_exclusive=venue_exclusive,
                field_complete=venue_complete,
                question=headline["q"],
            )
            if venue_exclusive and venue_raw_mass + 1e-9 >= SPECIALTY_FIELD_MASS_MIN
            else None
        )
        if venue_divisor is not None and venue_divisor > 1.0:
            normalize_display_probs(
                venue_rows,
                mutually_exclusive=venue_exclusive,
                field_complete=venue_complete,
                question=headline["q"],
            )
        for row in venue_rows:
            candidates_by_key[row["key"]][src_key] = round(row["probability"] * 100, 1)

    blended_exclusive = bool(venue_markets) and all(
        getattr(vm, "mutually_exclusive", None) is True for vm in venue_markets
    )
    blended_rows: list[dict] = []
    for name_key, c in candidates_by_key.items():
        source_inputs = [
            {"source": src_name, "probability": raw_by_source[src_name][name_key]}
            for src_name in ("kalshi", "polymarket")
            if name_key in raw_by_source[src_name]
        ]
        blended_prob = blend_probabilities(source_inputs) if source_inputs else 0.0
        if blended_prob is None and source_inputs:
            blended_prob = sum(inp["probability"] for inp in source_inputs) / len(
                source_inputs
            )
        blended_rows.append(
            {
                "id": name_key,
                "name": c["name"],
                "key": name_key,
                "probability": float(blended_prob or 0.0),
            }
        )

    blended_raw_mass = sum(float(r["probability"]) for r in blended_rows)
    blended_divisor = (
        display_probability_divisor(
            blended_rows,
            mutually_exclusive=blended_exclusive,
            field_complete=field_complete,
            question=headline_q,
        )
        if blended_exclusive and blended_raw_mass + 1e-9 >= SPECIALTY_FIELD_MASS_MIN
        else None
    )
    if blended_divisor is not None and blended_divisor > 1.0:
        normalize_display_probs(
            blended_rows,
            mutually_exclusive=blended_exclusive,
            field_complete=field_complete,
            question=headline_q,
        )

    candidates = []
    for row in blended_rows:
        c = candidates_by_key[row["key"]]
        c["merged"] = round(row["probability"] * 100, 1)
        # Sent for every candidate (#11949): `merged` is already rounded once, and a page
        # that rounds it again prints 13% for a 12.46% chance.
        c["rendered_percent"] = row.get(
            "rendered_percent", rendered_percent(row["probability"])
        )
        c["change_7d"] = None
        c["history"] = []
        candidates.append(c)

    candidates.sort(key=lambda c: -c["merged"])

    has_dual = kalshi_headline is not None and poly_headline is not None

    response = {
        "count": len(pres_markets),
        "headline_q": headline_q,
        "candidates": candidates[:14],
        # What the 14 leave out, so a page can say how big the field really is.
        "more_count": max(0, len(candidates) - 14),
        # What the chances above were divided by to add to 100. For the trend lines
        # below; `get_politics` takes it out before the answer is served.
        "field_divisor": blended_divisor if (blended_divisor or 0) > 1.0 else 1.0,
        "has_dual_source": has_dual,
        "kalshi_market_id": kalshi_headline["market_id"] if kalshi_headline else None,
        "poly_market_id": poly_headline["market_id"] if poly_headline else None,
        "side_markets": [row for row, _ in side_markets][:8],
    }
    return response, outcome_id_map


def _combined_history(
    readings: list[tuple[datetime, str, float]],
    field_divisor: float = 1.0,
) -> list[tuple[datetime, float]]:
    """One chance over time, from (time, venue, probability) rows, oldest first.

    Each reading is the blend of every venue's latest price, the number the bar
    beside it draws. A candidate two venues price used to keep both venues'
    readings in one list, so the gap between the venues was drawn as movement
    and `change_7d` could be nothing but that gap (#11949). The line starts once
    each venue has been read, or the second one's arrival would be a move too.
    A field that adds to more than 100 is shared out to 100, and its line with it:
    undivided, it ended on 35% beside a bar that says 31%.
    """
    from app.utils.futures_source_merge import blend_probabilities

    venues = {venue for _, venue, _ in readings}
    latest: dict[str, float] = {}
    line: list[tuple[datetime, float]] = []
    for at, venue, probability in readings:
        latest[venue] = probability
        if len(latest) < len(venues):
            continue
        chance = probability
        if len(venues) > 1:
            chance = blend_probabilities(
                [{"source": v, "probability": p} for v, p in latest.items()]
            )
        # Three decimals: a page that rounds 12.46 to 12.5 and then again prints 13%.
        line.append((at, round(float(chance) * 100 / field_divisor, 3)))
    return line


# ---------------------------------------------------------------------------
# Chamber control — find Senate/House control binary markets
# ---------------------------------------------------------------------------

# A chamber-control market ASKS WHO HOLDS THE CHAMBER. The old rule's middle
# arms were `republican.*senate` / `democrat.*senate` / `gop.*senate`: bare
# containment across `.*`, so ANY sentence naming a party and the chamber
# qualified. Measured against the real open population it matched five wrong
# markets and **zero right ones** (#8006):
#
#     MATCH  Republicans favored to win the Senate on Nate Silver's Bulletin by...?
#     MATCH  Will Democrats win all "core four" senate races?
#     MATCH  Republican Senate seats after the 2026 midterm elections?
#     MATCH  North Carolina Democratic Senate nominee?
#     MATCH  Republicans win Trifecta with Senate Supermajority in midterms?
#     no     Which party will win the U.S. Senate?        <- kalshi CONTROLS-2026
#     no     Which party will win the Senate in 2026?     <- polymarket 32224
#
# The first of those was live on `/politics` on 2026-09-22, publishing
# `10% R vs 90% D` from a question about when a newsletter would rate
# Republicans as favored, while `CONTROLS-2026` sat in the same congressional
# pool saying 60.5% D. Both genuine control markets are phrased "which party
# will win …", which the rule had no arm for at all — `control\s+…senate`
# requires the literal word "control".
#
# So the party-containment arms are GONE and the phrasings are named instead.
# The senate MAP's old keyword skip already knew "which party"; it fed the
# map, not this selector, which is how the gap survived.
_SENATE_CONTROL_RE = re.compile(
    r"(?:\bsenate\s+control\b"
    r"|\bcontrol\s+(?:of\s+)?(?:the\s+)?senate\b"
    r"|\bsenate\s+majority\b"
    r"|\bwhich\s+party\s+will\s+(?:win|control|hold)\b[^?]*\bsenate\b)",
    re.I,
)
_HOUSE_CONTROL_RE = re.compile(
    r"(?:\bhouse\s+control\b"
    r"|\bcontrol\s+(?:of\s+)?(?:the\s+)?house\b"
    r"|\bhouse\s+majority\b"
    r"|\bwhich\s+party\s+will\s+(?:win|control|hold)\b[^?]*\bhouse\b)",
    re.I,
)

# Chamber control is NATIONAL. The phrasing arms above would also admit "which
# party will win the Georgia state senate", which is a state race wearing the
# same sentence — and its two legs really are D-vs-R, so no structural gate
# downstream can tell it apart. The name is the only place that distinction
# exists, so it is made here.
_STATE_NAME_RE: re.Pattern | None = None


def _names_a_state(name: str) -> bool:
    """True if the market name names a US state (so it is not a national race)."""
    global _STATE_NAME_RE
    if _STATE_NAME_RE is None:
        _STATE_NAME_RE = re.compile(
            r"\b(?:" + "|".join(re.escape(s) for s in _STATE_ABBREV) + r")\b", re.I
        )
    return bool(_STATE_NAME_RE.search(name or ""))


def _extract_control_probs(market: FuturesMarket) -> dict | None:
    """Extract GOP/Dem probabilities from a control market.

    🔴 THE STRUCTURE GATE IS THE POINT, NOT THE WORD MATCHING (#8006). "Who
    holds the chamber" is a TWO-SIDED, mutually exclusive question: one party
    holds it or the other does. Anything with more live legs than that is a
    ladder, a date question or a field market that merely mentions a party and
    a chamber, and mining it for a `Yes`/`No` pair invents a number rather than
    reading one.

    The market this was written against, `59395529`, is five legs — `Yes`,
    `No`, and three DATES (`September 15`, `September 30`, `October 31`) —
    with `mutually_exclusive = false`, because the question is *when* a
    newsletter will rate Republicans as favored. The old code saw a leg
    literally named `yes`, saw `republican` in the title, and published
    `gop = 10.5 / dem = 89.5` as chamber control.
    """
    outcomes = [o for o in _clean_outcomes(market.outcomes) if (o.name or "").strip()]
    if not outcomes:
        return None

    # An explicitly non-exclusive market is not a two-sided question, whatever
    # its legs are named. (`None` is left alone: the column defaults True and
    # older rows predate it being written.)
    if getattr(market, "mutually_exclusive", None) is False:
        return None

    def _pct(o) -> float:
        return round(float(o.current_probability or 0) * 100, 1)

    gop = [o for o in outcomes if any(
        w in (o.name or "").lower() for w in ("republican", "gop", "(r)"))]
    dem = [o for o in outcomes if any(
        w in (o.name or "").lower() for w in ("democrat", "(d)"))]

    gop_prob = dem_prob = None
    if len(gop) == 1 and len(dem) == 1:
        # Party-named pair. Any OTHER leg must be inert — a placeholder such as
        # Polymarket's "Other" carrying no price. A third leg with a real price
        # means this is a field market, not a duel.
        named = {id(gop[0]), id(dem[0])}
        for o in outcomes:
            if id(o) not in named and o.current_probability is not None:
                return None
        gop_prob, dem_prob = _pct(gop[0]), _pct(dem[0])
    elif not gop and not dem:
        # Binary phrasing: "Will Republicans control the Senate?". Requires
        # EXACTLY the two legs and nothing else, so a `Yes` belonging to a
        # date ladder cannot be read as a party's chance.
        by_name = {(o.name or "").lower(): o for o in outcomes}
        if len(outcomes) == 2 and set(by_name) == {"yes", "no"}:
            market_name = (market.name or "").lower()
            yes = _pct(by_name["yes"])
            if "republican" in market_name or "gop" in market_name:
                gop_prob, dem_prob = yes, round(100 - yes, 1)
            elif "democrat" in market_name:
                dem_prob, gop_prob = yes, round(100 - yes, 1)

    if gop_prob is None or dem_prob is None:
        return None
    settled_winner: str | None = None
    for o in outcomes:
        if (
            getattr(o, "is_winner", None) is True
            and leg_is_graded(
                getattr(o, "is_winner", None),
                getattr(o, "resolution_source", None),
            )
        ):
            party = _stated_party(o.name or "")
            if party == "D":
                settled_winner = "Democratic Party"
            elif party == "R":
                settled_winner = "Republican Party"
            else:
                settled_winner = (o.name or "").strip() or None
            break
    if max(gop_prob, dem_prob) > 97 and not settled_winner:
        return None
    # `source` is additive and is the producer half of the badge fix: the card
    # renders `<SourceBadge source="both">` as a literal, so it asserts Kalshi
    # AND Polymarket agreement over a number that comes from one market (#8006).
    # The consumer half is ux's — this route cannot claim it.
    out = {
        "gop": gop_prob,
        "dem": dem_prob,
        "market_id": market.id,
        "source": _source(market) or None,
    }
    if settled_winner:
        out["winner"] = settled_winner
    return out


def _load_registered_chamber_control() -> tuple[tuple[int, ...], int]:
    """Read chamber-control market IDs and cycle year from the midterms manifest & twin register."""
    from app.utils.midterms_collection import MANIFEST, MIDTERMS_TWIN_REGISTER

    primary_ids = {
        int(mid)
        for section in MANIFEST.get("sections", ())
        if section.get("key") == "congress_control"
        for mid in section.get("market_ids", ())
    }
    ids: list[int] = sorted(primary_ids)
    for entry in MIDTERMS_TWIN_REGISTER:
        if (
            entry.kalshi_market_id in primary_ids
            and entry.polymarket_market_id is not None
        ):
            ids.append(int(entry.polymarket_market_id))
    slug_match = re.search(r"(20\d\d)", str(MANIFEST.get("slug") or ""))
    cycle_year = int(slug_match.group(1)) if slug_match else 2026
    return tuple(ids), cycle_year


_REGISTERED_CHAMBER_CONTROL_IDS, _REGISTERED_CHAMBER_CYCLE_YEAR = (
    _load_registered_chamber_control()
)
_CONTROL_CYCLE_YEAR_RE = re.compile(r"\b(20\d\d)\b")
_CONTROL_TICKER_YEAR_RE = re.compile(r"-(20\d\d|\d{2})(?:-|$)")


def _control_cycle_year(market: FuturesMarket) -> int | None:
    """Election cycle year for a chamber-control market (e.g. 2026 vs 2028)."""
    m = _CONTROL_CYCLE_YEAR_RE.search(market.name or "")
    if m:
        return int(m.group(1))
    t = _CONTROL_TICKER_YEAR_RE.search(getattr(market, "external_id", None) or "")
    if t:
        raw = t.group(1)
        return int(raw) if len(raw) == 4 else 2000 + int(raw)
    if getattr(market, "id", None) in _REGISTERED_CHAMBER_CONTROL_IDS:
        return _REGISTERED_CHAMBER_CYCLE_YEAR
    return None


def _control_candidates(
    markets: list[FuturesMarket], pattern: re.Pattern
) -> list[dict]:
    """Every market that both READS as a chamber-control question and IS one."""
    staged: list[tuple[int | None, dict]] = []
    for m in markets:
        name = m.name or ""
        if not pattern.search(name) or _names_a_state(name):
            continue
        probs = _extract_control_probs(m)
        if not probs:
            continue
        if (
            _is_resolved(m) or getattr(m, "status", "open") != "open"
        ) and not probs.get("winner"):
            continue
        staged.append((_control_cycle_year(m), probs))
    years = [y for y, _ in staged if y is not None]
    nearest_year = min(years) if years else None
    return [
        probs
        for y, probs in staged
        if nearest_year is None or y is None or y == nearest_year
    ]


def _best_control(candidates: list[dict]) -> dict | None:
    """Pick one chamber-control market, deterministically.

    The old loop took the FIRST regex hit in pool order and stopped, so which
    market answered "who holds the Senate" depended on query ordering — and on
    2026-09-22 that was a newsletter-rating question. Ordering is not a
    tie-break, so rank instead: the closer a candidate's two sides are to a
    true complement the more it behaves like a duel, then a stable source
    preference, then the id. Every term is total, so the result cannot wobble
    between requests.
    """
    if not candidates:
        return None
    src_rank = {"kalshi": 0, "polymarket": 1}
    return min(
        candidates,
        key=lambda c: (
            abs(c["gop"] + c["dem"] - 100),
            src_rank.get(c.get("source") or "", 9),
            c["market_id"],
        ),
    )


def _find_chamber_control(congressional_markets: list[FuturesMarket]) -> dict:
    return {
        "senate": _best_control(
            _control_candidates(congressional_markets, _SENATE_CONTROL_RE)
        ),
        "house": _best_control(
            _control_candidates(congressional_markets, _HOUSE_CONTROL_RE)
        ),
    }


# ---------------------------------------------------------------------------
# Senate map — per-state Dem win probability
# ---------------------------------------------------------------------------

_STATE_ABBREV: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY",
}

# #9199: the map is one question per state — "who wins this state's U.S. Senate
# seat" — so it is read ONLY off a market that asks exactly that. The old
# builder took the FIRST congressional market whose name contained a state, in
# heap order (the query has no ORDER BY), and production painted Maryland 7% D
# off "Maryland State Senate District 2 winner?" and coloured 14 states with no
# 2026 race off their "(2028)" seats. Anchored at both ends, so "Texas State
# Senate", "District 2", county, primary, margin, turnout and combo questions
# cannot match. Venue shapes (measured 2026-09-27): Kalshi "Texas Senate
# winner?" / "... winner? (2028)" / "... winner? (Person)", Polymarket "Texas
# Senate Election Winner".
_STATE_NAME_ALT = "|".join(
    re.escape(n) for n in sorted(_STATE_ABBREV, key=len, reverse=True)
)
_SENATE_SEAT_RE = re.compile(
    rf"^(?:who (?:wins|will win) (?:the )?)?(?P<state>{_STATE_NAME_ALT}) senate "
    r"(?:election winner|winner|race|election)"
    r"(?: (?P<year>20\d\d))?\??(?: \((?:person|(?P<year2>20\d\d))\))?\s*\??$",
    re.I,
)
# Kalshi's year suffix: SENATETX-26, KXSENATELA-26NOV, KXIASENATE-26.
_SENATE_TICKER_YEAR_RE = re.compile(r"-(\d{2})(?:[A-Z]{3})?(?:-|$)")


def _senate_seat(market: FuturesMarket) -> tuple[str, int | None] | None:
    """(state, election year) if this market asks who wins a state's Senate seat.

    The state is read from the NAME, never the ticker: Kalshi files Kentucky's
    2026 seat as `SENATELA-26`. The year is the name's own "(2028)" first, then
    the ticker's two-digit suffix, then the resolution date rounded down to an
    even year (federal elections are even-year; seats resolve the next January).
    None when nothing states it — a yearless name is the venue's current race.
    """
    m = _SENATE_SEAT_RE.match((market.name or "").strip())
    if not m:
        return None
    state = _STATE_ABBREV[m.group("state").lower()]
    year_text = m.group("year") or m.group("year2")
    if year_text:
        return state, int(year_text)
    t = _SENATE_TICKER_YEAR_RE.search(market.external_id or "")
    if t:
        return state, 2000 + int(t.group(1))
    if market.resolution_date is not None:
        y = market.resolution_date.year
        return state, y if y % 2 == 0 else y - 1
    return state, None


def _stated_party(name: str) -> str:
    """The party an outcome's own text STATES — "(D)", "Democratic party" — else "".

    Deliberately not `_detect_party`: its surname allowlists are substring
    matches, so "Barry Moore" (R, Alabama) reads D off "moore", and "Scott
    Colom" (D, Mississippi) reads R off "scott". A state's colour on the map is
    a claim about a real race; it is made only on the venue's own word.
    """
    n = name.lower()
    if "republican" in n or "(r)" in n:
        return "R"
    if "democrat" in n or "(d)" in n:
        return "D"
    return ""


def _extract_dem_prob(market: FuturesMarket) -> float | None:
    outcomes = [o for o in _clean_outcomes(market.outcomes) if (o.name or "").strip()]
    if not outcomes:
        return None
    for o in outcomes:
        if _stated_party(o.name or "") == "D":
            return float(o.current_probability or 0)
    market_name = (market.name or "").lower()
    if len(outcomes) <= 2:
        for o in outcomes:
            oname = (o.name or "").lower()
            prob = float(o.current_probability or 0)
            if oname in ("yes", "true"):
                if "republican" in market_name or "gop" in market_name:
                    return 1.0 - prob
                if "democrat" in market_name:
                    return prob
        # Two-way only: in a wider field (an Independent, say) the rest of the
        # book is not the Democrat's.
        for o in outcomes:
            if _stated_party(o.name or "") == "R":
                return 1.0 - float(o.current_probability or 0)
    return None


def _build_senate_map(
    congressional_markets: list[FuturesMarket], *, now: datetime | None = None
) -> dict[str, float]:
    """Per-state Dem chance of the Senate seat, for the NEAREST election cycle only.

    Order-independent: every venue's seat market for the state is blended (a
    plain mean of the ones that state a Democrat's price), so the colour no
    longer depends on which row the heap returned first. A state whose only
    open seat market is a later cycle is left off rather than painted with a
    race two years out; once the near cycle resolves, the next one is nearest.
    """
    seats: list[tuple[str, int | None, float]] = []
    for m in congressional_markets:
        # No `_is_resolved` price test here: it calls any leg at 99% settled,
        # which greyed out Rhode Island (Reed 99%) — the safest seats vanished
        # from the map. The pool is already filtered by `market_reads_settled`,
        # the shared settlement answer, before it reaches this builder.
        seat = _senate_seat(m)
        if seat is None:
            continue
        # An ungraded 2026 seat is still awaiting a result, not a forecast for
        # the next election. Retire its colour without inferring its winner.
        if seat[1] == 2026 and now is not None and now >= _MIDTERMS_2026_PASSED_UTC:
            continue
        dem_prob = _extract_dem_prob(m)
        if dem_prob is None:
            continue
        seats.append((seat[0], seat[1], dem_prob))
    years = [y for _, y, _ in seats if y is not None]
    cycle = min(years) if years else None
    by_state: dict[str, list[float]] = defaultdict(list)
    for state, year, dem_prob in seats:
        if year is None or year == cycle:
            by_state[state].append(dem_prob)
    return {
        state: round(sum(ps) / len(ps) * 100, 1)
        for state, ps in sorted(by_state.items())
    }


# ---------------------------------------------------------------------------
# Cross-source matching — find markets on both Kalshi & Polymarket
# ---------------------------------------------------------------------------

def _cross_source_row_fn(now: datetime):
    """The row builder `find_cross_source_markets` spends, bound to one clock.

    A FACTORY rather than a plain function because `market_row_fn` is called
    per market with one argument, and #3758 made the row a function of the
    clock as well as the market. Binding `now` once at the call site keeps every
    row on the page answering the same instant — a per-row `datetime.now()`
    would let two rungs of the same ladder be judged against two clocks.
    """

    def build(market: FuturesMarket) -> dict | None:
        row = _market_row(market, now=now)
        if not row:
            return None
        if row["outcome_count"] <= 2 and row["prob"] > 95:
            return None
        row["theme"] = _classify_theme(market)
        return row

    return build


# ---------------------------------------------------------------------------
# Main endpoint
# ---------------------------------------------------------------------------

POLITICS_CACHE_KEY = "bainluck:category:politics"
POLITICS_STALE_KEY = "bainluck:category:politics:stale"
# 24h, matching STALE_CACHE_TTL in tasks/precompute_category_pages.py. The primary
# key lives 2h against an hourly beat; the mirror has to outlive a beat outage, not
# a beat gap, so it is an order of magnitude longer on purpose.
POLITICS_STALE_TTL = 86400


async def _write_politics_stale(response: dict) -> None:
    """Mirror a freshly-built response so the NEXT cold request is cheap.

    Never raises: a failed mirror write must not turn a good response into a 500.
    """
    from app.tasks.redis_state import get_async_redis_client

    try:
        rc = get_async_redis_client()
        try:
            await rc.set(
                POLITICS_STALE_KEY,
                json.dumps(response, default=str),
                ex=POLITICS_STALE_TTL,
            )
        finally:
            await rc.aclose()
    except Exception:
        logger.warning("Politics: stale mirror write failed", exc_info=True)


@router.get("")
async def get_politics_cached(db: AsyncSession = Depends(get_db)):
    """Return all politics market data (Redis-cached, precomputed hourly).

    Three tiers in order: the hourly primary key, a 24h stale mirror, then a live
    rebuild. Politics was the only page in this family with no middle tier, so a
    lapsed primary key sent every visitor through the full rebuild — measured at
    **10.4s** by the warmer's own rail on 2026-08-09, against a 294ms cache hit
    (#1607). The mirror converts that outage from "ten seconds" to "a few hours
    stale", which on a page of multi-week election markets is not a visible
    difference.

    Deliberately NO request deadline here. The sibling economics route wraps its
    rebuild in ``asyncio.wait_for(..., 25)`` and returns ``{"themes": {}}`` when it
    fires; LAT-P002 was reverted from master for exactly that shape — a bound that
    trips on a healthy build serves a confidently wrong answer. Slow is a worse
    answer than fast; empty is a worse answer than slow.
    """
    from app.tasks.redis_state import get_async_redis_client

    # "Redis said no such key" and "Redis did not answer" are different facts and
    # must not collapse into one silent fall-through (gotcha #53).
    cache_state = "miss"
    try:
        rc = get_async_redis_client()
        try:
            cached = await rc.get(POLITICS_CACHE_KEY)
            if cached:
                return json.loads(cached)
            stale = await rc.get(POLITICS_STALE_KEY)
            if stale:
                logger.info("Politics: primary cache miss — serving stale mirror")
                return json.loads(stale)
        finally:
            # The previous version leaked the connection whenever the GET raised.
            await rc.aclose()
    except Exception:
        cache_state = "unavailable"
        logger.warning("Politics: cache read failed", exc_info=True)

    # Both tiers empty. Loud, because this is the 10s path and the old code took
    # it in total silence — which is why #1607 read a dead cache as a slow query.
    logger.warning(
        "Politics: cache %s — rebuilding live on the request path", cache_state
    )
    response = await get_politics(db)
    await _write_politics_stale(response)
    return response


async def get_politics(db: AsyncSession, stage_ms: dict | None = None):
    """Build politics response from database (called by precompute task + fallback).

    ``stage_ms`` is an optional out-parameter. When a dict is passed, per-stage wall
    times are recorded into it. The hourly warmer passes one, so the cold build's
    dominant stage is readable from ``/api/admin/category-precompute/last`` — no
    debug flag on the public route, and no production ``EXPLAIN`` rail, which this
    environment does not have. Attribution is measured where the build already
    runs rather than inferred from the outside.
    """
    now = datetime.now(timezone.utc)

    def _mark(name: str, t0: float) -> float:
        if stage_ms is not None:
            stage_ms[name] = round((time.perf_counter() - t0) * 1000, 1)
        return time.perf_counter()

    _t = time.perf_counter()

    result = await db.execute(
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(
            or_(
                FuturesMarket.llm_sport_category.in_(["politics", "geopolitics"]),
                # Case-SENSITIVE prefix match, deliberately (LAT-P023, #1607).
                # LAT-P016's own rail named `market_query` the dominant stage of
                # the cold build: 7,332ms of 10,437ms (70%). These arms cannot use
                # an index either way — one unindexable arm inside the top-level
                # OR makes the planner filter every open market — but ILIKE also
                # case-folds each of ~83K rows in a UTF-8 collation, where LIKE is
                # a byte-prefix compare. Measured in production 2026-08-10:
                # 1,021ms -> 188ms (5.4x) for the arms alone.
                #
                # Equivalence was MEASURED, not assumed, and in a SINGLE snapshot:
                # two separate counts drift (~4K markets closed during that
                # session, so the naive before/after looked like a 131-row
                # regression that did not exist). One scan, four aggregates:
                # ilike_n=563, like_n=563, only_ilike=0, only_like=0.
                #
                # Safe because Kalshi series tickers are uppercase by API contract
                # and all 563 matching rows measured uppercase. The guard test
                # `test_ticker_arm_uses_case_sensitive_like` holds us to it.
                *[FuturesMarket.external_id.like(f"{prefix.upper()}%")
                  for prefix, _ in _THEME_BY_TICKER],
            ),
            or_(
                FuturesMarket.status == "open",
                FuturesMarket.id.in_(_REGISTERED_CHAMBER_CONTROL_IDS),
            ),
        )
    )
    all_markets = list(result.scalars().unique().all())
    _t = _mark("market_query", _t)

    # Collapse Polymarket sub-markets sharing a group_id into a single
    # representative market with merged outcomes (BR62 / #487).
    all_markets = group_markets_by_group_id(all_markets)
    _t = _mark("group_by_group_id", _t)

    def _leader_prob(m):
        outcomes = sorted(
            (m.outcomes or []),
            key=lambda o: float(o.current_probability or 0),
            reverse=True,
        )
        return float(outcomes[0].current_probability) if outcomes and outcomes[0].current_probability else None

    stale_cutoff = now - timedelta(days=7)
    themed: dict[str, list] = defaultdict(list)
    # The markets this page is willing to RENDER — appended at the BOTTOM of
    # this loop, so every rejection gate in it counts, not just the first one.
    #
    # 🔴 CERT-540 BLOCKED THE FIRST VERSION, WHICH APPENDED HERE AT THE TOP.
    # UX-P194-1 fed the spotlight the survivors of `should_exclude_from_featured`
    # alone, on the reasoning that the three gates below answer "is this market
    # on-topic / decided", not "is it fit to feature", and that a production
    # census showed 0 of 8 live cards failing them. That census was evidence of
    # PRESENT ABSENCE and not a class guard, and the cert built two pairs that
    # walked through it: a settled-open winner pair and an NBA pair mislabelled
    # `llm_sport_category='politics'`. Both were absent from every theme section
    # and both still came back as the page's sole spotlight card.
    #
    # The rule is now the simple one, and it is the same on all three category
    # routes: THE SPOTLIGHT IS FED WHAT THE PAGE ACCEPTED. A market that could
    # not earn a theme section cannot headline the page above them.
    #
    # ⚠️ A NEW GATE GOES ABOVE THIS APPEND, NOT BELOW IT. The coupling is
    # positional, and `TestTheSpotlightIsASubsetOfWhatThePageRenders` in
    # tests/integration/test_route_category_spotlight_featured_gate_uxp194.py
    # is what notices when it is broken.
    #
    # Measured on production 2026-08-31, before this repair: of the 19 live
    # spotlight cards across the three pages, the three gates below remove
    # **0** — 8 of 8 `/politics`, 8 of 8 `/entertainment`, 3 of 3 `/economics`
    # survive. The class closes at no cost to today's page.
    spotlight_eligible: list = []
    # #9199: the Senate map's own pool. A map colour is not a featured card, so
    # it is chosen by the anchored seat test rather than the theme, and the
    # featured PRICE cap does not apply to it. Both cut real 2026 races:
    # `probability_extreme` (leader > 0.98) dropped Rhode Island (Reed 99%),
    # Delaware and West Virginia, and `_classify_theme` filed "New Mexico
    # Senate winner?" under `international` off "Mexico". Every other gate
    # below — settled, stale, off-topic — still applies to the map.
    senate_seat_markets: list = []
    for m in all_markets:
        featured_block = should_exclude_from_featured(
            m.name, m.llm_sport_category, m.status, _leader_prob(m), now,
        )
        is_seat = _senate_seat(m) is not None
        # #6704: a ladder is not decided because its easiest rung is.
        only_as_a_ladder = (
            featured_block == "probability_extreme"
            and _is_open_from_the_middle(m, now)
        )
        if only_as_a_ladder:
            featured_block = None
        if featured_block and not (featured_block == "probability_extreme" and is_seat):
            continue
        if _is_non_politics(m):
            continue
        # CERT-452: a decided election must not render as an open question.
        # None of the filters around this one can see settlement — `status` is
        # `'open'` on a settled Kalshi market (gotcha #33) and the stale cutoff
        # reads `resolution_date`, which on the named specimen
        # `KXGAPRIMARY1R-26MAY19` says 2027 for a primary held in May. The one
        # shared read-side answer lives in `futures_liveness`; measured
        # 2026-08-30 it removes 280 of the 305 settled politics markets that
        # render today and keeps the 25 genuine independent bundles.
        if market_reads_settled(m, now=now):
            continue
        # #9330: a months-old price is not a live card, and the settled test
        # above cannot see a market the venue purged before anyone graded it.
        if _last_priced_before_the_venue_forgets(m, now):
            continue
        if m.resolution_date and m.resolution_date < stale_cutoff:
            continue
        # #7321: the margin-of-victory / voter-turnout / vote-percent /
        # House-district families Alex hard-excluded from Discover on
        # 2026-06-24 (#968, #971). The ruling was written against Discover's
        # route, so this page never inherited it: measured on the served bank
        # 2026-09-20 04:25Z, 18 of the 60 cards rendered were these families —
        # `other` was 6 of 6, `gubernatorial` 6 of 10, and the section's first
        # screenful read "Nevada Governor election: Joe Lombardo vote percent —
        # At least 56%, 2%", which tells a reader nothing about who wins.
        #
        # They lead rather than trail because #7251 sorts each section
        # most-OPEN-first and `_decidedness` CLAMPS to 0 for any multi-outcome
        # market whose leading rung sits below the flat line (100/n). A ladder
        # whose every rung is 1-2% is therefore scored maximally open when it
        # is in fact all but settled, so the sort promotes exactly the cards
        # with the least to say. Suppressing the family is the fix; widening
        # `_decidedness` is not, because these do not belong on the page at
        # any rank.
        #
        # Every section renders AT its cap (10/10/12/10/12/6 against pools of
        # 889/333/146/36/458/3961), so the slice is binding everywhere and
        # what is dropped here backfills from the same sorted pool.
        if hard_excluded_family(m.name, m.external_id):
            continue
        if _finished_midterms_market(m, now):
            continue
        if is_seat:
            senate_seat_markets.append(m)
        if featured_block:
            continue
        if not only_as_a_ladder:
            spotlight_eligible.append(m)
        theme = _classify_theme(m)
        themed[theme].append(m)
    _t = _mark("theme_classify", _t)

    def build_section(markets: list, limit: int = 10) -> list[dict]:
        # PAIRED WITH THE MARKET, not just the row: the volume floor in
        # `_by_uncertainty` reads a column that never enters the served row.
        # `volume` is an internal signal and stays out of the payload (#7251).
        pairs: list[tuple[dict, FuturesMarket]] = []
        for m in markets:
            row = _market_row(m, now=now, from_the_middle=True)
            if not row:
                continue
            if row["outcome_count"] <= 2 and row["prob"] > 95:
                continue
            pairs.append((row, m))
        pairs.sort(key=lambda rm: _by_uncertainty(*rm))
        return _take_without_venue_twins(pairs, limit)

    # Presidential — dual-source merge
    presidential, outcome_id_map = _build_presidential(
        themed.get("presidential", []), now=now
    )
    field_divisor = presidential.pop("field_divisor")
    _t = _mark("presidential", _t)

    # ── Presidential candidate history (30d, downsampled to 50pts) ──
    if outcome_id_map:
        cutoff = now - timedelta(days=30)
        # Column select, NOT entity select (LAT-P023, #1607). Three fields are
        # read below and the rows are immediately downsampled to <=50 points per
        # candidate, but the entity form hydrated a full FuturesOddsSnapshot ORM
        # object, with identity-map bookkeeping, for every row. Measured in
        # production 2026-08-10: 15,413 rows on the two headline markets (15,183
        # poly + 230 kalshi). Rows and output are identical.
        #
        # This is a MEMORY change, not a speed one, and the distinction is the
        # point: LAT-P016's rail puts `presidential_history` at 120.8ms, so there
        # is almost no wall time here to win. What it removes is 15K objects from
        # a build running two-per-dyno on a 512MB Standard-1X whose warmer is
        # being hard-killed far more often than it completes.
        hist_result = await db.execute(
            select(
                FuturesOddsSnapshot.outcome_id,
                FuturesOddsSnapshot.captured_at,
                FuturesOddsSnapshot.probability,
            )
            .where(
                FuturesOddsSnapshot.outcome_id.in_(list(outcome_id_map.keys())),
                FuturesOddsSnapshot.captured_at >= cutoff,
            )
            .order_by(FuturesOddsSnapshot.captured_at)
        )

        venue_by_outcome = {
            o.id: _source(m)
            for m in themed.get("presidential", [])
            for o in m.outcomes
        }
        readings: dict[str, list[tuple[datetime, str, float]]] = defaultdict(list)
        for snap_outcome_id, captured_at, probability in hist_result.all():
            cand_key = outcome_id_map.get(snap_outcome_id)
            if cand_key and probability is not None:
                venue = venue_by_outcome.get(snap_outcome_id) or ""
                readings[cand_key].append((captured_at, venue, float(probability)))

        seven_days_ago = now - timedelta(days=7)
        for c in presidential["candidates"]:
            key = c["name"].lower()
            raw = _combined_history(readings.get(key, []), field_divisor)
            if raw:
                past = [p for t, p in raw if t <= seven_days_ago]
                c["change_7d"] = (
                    round(raw[-1][1] - past[-1], 1) if past else None
                )
                if len(raw) > 50:
                    step = len(raw) / 50
                    idx = sorted(
                        set(int(i * step) for i in range(50)) | {len(raw) - 1}
                    )
                    raw = [raw[i] for i in idx]
                c["history"] = [
                    {"t": t.isoformat(), "p": p} for t, p in raw
                ]
    _t = _mark("presidential_history", _t)

    # Congressional — with chamber control + senate map
    congressional_markets = themed.get("congressional", [])
    chamber_control_pool = list(congressional_markets) + [
        m
        for m in all_markets
        if getattr(m, "id", None) in _REGISTERED_CHAMBER_CONTROL_IDS
        and m not in congressional_markets
    ]
    chamber_control = _find_chamber_control(chamber_control_pool)
    senate_map = _build_senate_map(senate_seat_markets, now=now)
    _t = _mark("congressional", _t)

    # Cross-source spotlight — fed the set this page ACCEPTED, not `all_markets`.
    # A market this page already refused to put in a theme section must not
    # reappear as its headline source disagreement. UX-P194-1 / CERT-540.
    cross_source = find_cross_source_markets(
        list(spotlight_eligible), market_row_fn=_cross_source_row_fn(now)
    )
    _t = _mark("cross_source", _t)

    themes = {
        "presidential": presidential,
        "congressional": {
            "count": len(congressional_markets),
            "markets": build_section(congressional_markets),
            "chamber_control": chamber_control,
            "senate_map": senate_map if senate_map else None,
        },
        "gubernatorial": {
            "count": len(themed.get("gubernatorial", [])),
            "markets": build_section(themed.get("gubernatorial", [])),
        },
        "policy": {
            "count": len(themed.get("policy", [])),
            "markets": build_section(themed.get("policy", []), 12),
        },
        "scotus": {
            "count": len(themed.get("scotus", [])),
            "markets": build_section(themed.get("scotus", [])),
        },
        "international": {
            "count": len(themed.get("international", [])),
            "markets": build_section(themed.get("international", []), 12),
        },
        "other": {
            "count": len(themed.get("other", [])),
            "markets": build_section(themed.get("other", []), 6),
        },
    }
    # #6978: THE HERO COUNTS WHAT THE PAGE CAN REACH, and this is the only
    # place that knows what that is.
    #
    # It used to be `len(all_markets)` — the PRE-GATE pool, taken before the
    # loop above drops a market for being off-topic, settled
    # (`market_reads_settled`), past its stale cutoff, or a hard-excluded
    # family (#7321). Measured on the served bank 2026-09-20: the hero said
    # **6,965** while the page's own chips summed to **6,230**, so 735 of the
    # markets it advertised were reachable from nowhere on the page — and it
    # called them "active" while the route had dropped most of them for
    # reading SETTLED, which is the opposite.
    #
    # Summing the served sections rather than `themed` is deliberate and is
    # what makes this correct on `/economics` too, where the two differ: every
    # bucket `_classify_theme` can return is a section HERE, but there the
    # catch-all `other` bucket is accepted by the loop and served by nothing,
    # so `sum(len(v) for v in themed.values())` would still name ~1,300
    # markets the reader cannot get to. The section counts are the page's own
    # answer to "what can I reach", and the All chip
    # (`frontend/app/politics/page.tsx`, `Object.values(counts).reduce`) sums
    # exactly these — which is why the two now agree by construction.
    #
    # ⚠️ Indexed, not `.get(..., 0)`. A future section with no `count` must
    # fail loudly in the guard rather than quietly shrink the hero.
    total = sum(t["count"] for t in themes.values())

    by_source = {
        "kalshi": sum(1 for m in all_markets if _source(m) == "kalshi"),
        "polymarket": sum(1 for m in all_markets if _source(m) == "polymarket"),
    }
    _mark("sections", _t)

    # #10084 — the question a card asks is the one its market page asks.
    return clean_served_questions({
        "total_markets": total,
        "updated_at": now.isoformat(),
        "themes": themes,
        "cross_source": cross_source,
        "by_source": by_source,
    })

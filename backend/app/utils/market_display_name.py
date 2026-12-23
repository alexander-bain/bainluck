"""The display form of a prediction-market question.

#3513: Polymarket publishes a GROUP TEMPLATE as the event title and a fully
written question for every member in the same payload. We ingest the template
into ``futures_markets.name``, so a Discover card asks the reader a question
with a hole in it — "Netanyahu out by...?", "Kraken IPO by ___ ?".

Measured on production 2026-09-16 02:2xZ (counted with a Postgres REGEX,
because a bare ``_`` is a LIKE wildcard and ``LIKE '%___%'`` matches any three
characters): **2,626 markets carry a blank — 372 open, 2,254 resolved.** Every
one of the 372 open rows is polymarket; no other source has one.

This module is the render-time half of that issue. It never reconstructs the
missing words — that is the ingest-side join against Polymarket's
``markets[].question`` / ``groupItemTitle``, which stays open on #3513. It has
two rules, and each one only fires on a shape that has been read end to end:

  TRAILING (``_strip_trailing_blank``) — removes a placeholder sitting at the
      END of the question together with the preposition that governed it.
      "Netanyahu out by...?" -> "Netanyahu out?".

  OBJECT SLOT (``_rewrite_object_slot``) — the blank is the direct object of a
      verb, so there is nothing to strip and deleting it in place leaves "Will
      EUR/USD hit in 2026?". The yes/no question becomes the wh-question it was
      always asking: "What will EUR/USD hit in 2026?". See that function.

🔴 POPULATIONS DELIBERATELY LEFT EXACTLY AS THEY ARE, because for them any
rewrite yields a card WORSE than the one it replaces:

  DIRECTIONAL with no verb (3 of 36 open rows, 2026-09-25) — "Amazon 2026
      capex above ___?", "OpenAI IPO closing market cap above ___ ?".
      "above" is not a locator, it is the comparison the ladder is made of.
      The rungs $305 · 92%, $310 · 84% are only coherent as "above $305"; drop
      the word and they read as "at $305" — 92% and 84% for two different exact
      prices, which is nonsense. A truthful-but-ugly headline would become a
      clean-looking lie, so these wait for the join.

      The other 33 are the three stock-ticker templates the THIRD rule
      (``_rewrite_directional``) reaches: they carry a price VERB, so the
      question can be re-asked as "How high will X close …?" — a question
      whose every answer is a floor, which is what each "above" rung is.

  ADJECTIVE SLOT (19 distinct names measured, 2 of them open) — "Will MrBeast
      hit ___ Billion views by June 30?", "Will USD hit ___ Iranian rials by
      March 31?", "Will Crude Oil (CL) hit__ Week of March 16?"
      These reach the object-slot pattern and are refused by its TAIL test: the
      blank qualifies the words after it rather than standing in for them, so
      the rewrite would print "What will MrBeast hit Billion views by June
      30?". Refused by a measured rule, not by a name list.

  EMBEDDED, everything else (13 of the 52 open rows left) — "Will Claude go
      down on __ days in September?", "Will Venezuelan crude oil production
      reach __ barrels per day in 2026?": a blank mid-sentence under no rule
      here. The four "Will any AI model reach ___ … Arena Score by D?" rows
      that sat in this class now have a FOURTH rule (``_rewrite_score_slot``)
      because one of them reached page one of Discover on 2026-09-26.

Applied to the live open population: 87 rows printed a hole after the trailing
rule alone, **52 after both** (37 + 2 + 13 above). That is the honest remainder
and it is what the ingest join is for; it is not a silent gap.

All three carve-outs are pinned by CONTROL tests that assert byte-identity.

THE RULE THIS MODULE FOLLOWS: clean a name where it is **printed**, never where
it is **interpreted**. ``feed.py`` also passes ``market.name`` into
``humanize_binary_outcome_name``, ``_is_model_question`` and a ``\\bvs\\b``
probe — those read the name to make a decision, and normalising their input
would change behaviour rather than presentation. Call sites are listed in the
issue; this module is applied only at display boundaries.

Pure: imports ``re`` and nothing else, so any route may call it.
"""

import re

from app.utils.market_label_normalization import rewrite_playoff_round_shorthand

#: A template blank, wherever it sits. 2+ underscores rather than 3+ because
#: Polymarket writes both widths for the same template — "Anthropic IPO by __?"
#: and "Kraken IPO by ___ ?" are the same defect — and 3+ dots rather than
#: exactly 3 because two production names carry four.
_BLANK = r"(?:_{2,}|\.{3,})"

# The blank plus the question mark it swallowed. ``\Z`` anchors it to the end:
# an embedded blank (real text after it) never matches here, which is the
# EMBEDDED carve-out above and the reason the object-slot rule below exists.
_TRAILING_BLANK = re.compile(_BLANK + r"\s*(\??)\s*\Z")

# Measured over the 326 trailing-blank markets on production 2026-09-15, the
# governing word is one of exactly six, and every one is a preposition — there
# is not a verb among them. That is why dropping the word is safe HERE and
# would not be in general, and it is why this is a closed list rather than a
# part-of-speech rule: a pattern would reach names nobody has reasoned about.
#
# "above" is measured (15) and is deliberately ABSENT — see the module
# docstring. A word not on this list leaves the name untouched, i.e. exactly
# what a reader sees today, so the default of this allowlist is the status quo
# and never a plausible-looking wrong answer.
_STRIPPABLE_PREPOSITIONS = ("by", "on", "at", "through", "as")


# --- the object-slot rule (the second half of #3513) -------------------------
#
# 37 open markets (and 66 distinct resolved names) put the blank straight after
# a verb, where the trailing rule cannot reach it and deleting it in place
# yields "Will EUR/USD hit in 2026?", which is not a sentence. In 35 of the 37
# the blank is a true DIRECT OBJECT:
#
#     Will OpenAI's valuation hit __ by December 31?
#     What will Gold (GC) hit__ by end of December?
#
# The rewrite is a yes/no question turned into the wh-question it was always
# asking — "What will OpenAI's valuation hit by December 31?" — with the ladder
# supplying the candidate values. Nothing is dropped, so nothing becomes a lie:
# unlike "above", ``hit`` is not a comparator, it is the verb, and it survives.
#
# 🔴 THIS IS NOT OUR PHRASING. Polymarket publishes both forms for the same
# family: 558 of our rows (52 open) already arrive as "What will Fed Rate hit
# before 2027?", "What will S&P 500 (SPX) hit by end of December?", blank-free
# and from the same venue. The rewrite makes a holed row read like its own
# siblings — measured 2026-09-16, not invented here.
_OBJECT_SLOT_VERBS = ("hit",)

# The tail must open with a preposition, i.e. the blank really was the object
# and the sentence resumes with a when/where phrase. Measured over the 37:
# "by" and "in" are the only two that occur, and the other four are the same
# grammatical class ("...hit before 2027?" reads exactly as well). A word off
# this list means the blank was an ADJECTIVE slot in front of a noun —
# "hit ___ Million subscribers", "reach ___ Arena Score" — where the rewrite
# produces "What will MrBeast hit Million subscribers?" and is worse than the
# hole. 2 open rows are refused on exactly this, and 17 distinct resolved names
# the list was never written against — which is why it is a rule about the
# tail and not a list of names.
_OBJECT_SLOT_TAIL_OPENERS = ("by", "in", "on", "at", "before", "through")

_OBJECT_SLOT = re.compile(
    r"\A(?:Will|What will)\s+(?P<subject>.+?)\s+"
    r"(?P<verb>"
    + "|".join(_OBJECT_SLOT_VERBS)
    + r")\s*"
    + _BLANK
    + r"\s*(?P<tail>.*?)\s*\?\Z"
)


def _rewrite_object_slot(name: str) -> str:
    """Turn "Will X hit __ by D?" into "What will X hit by D?".

    Returns ``name`` byte-identical unless the whole shape matches: a
    ``Will``/``What will`` question, a measured verb, a blank sitting directly
    after that verb, and a tail that either is empty or opens with a measured
    preposition.
    """
    match = _OBJECT_SLOT.match(name.strip())
    if match is None:
        return name

    tail = match.group("tail")
    if tail and tail.split()[0].lower() not in _OBJECT_SLOT_TAIL_OPENERS:
        return name

    head = f"What will {match.group('subject')} {match.group('verb')}"
    return f"{head} {tail}?" if tail else f"{head}?"


# --- the directional rule (the third half of #3513) --------------------------
#
# The directional carve-out above refused to DROP "above": the rungs are only
# coherent as floors. It did not have to keep the blank, because the question
# can be re-asked so that "above" is no longer needed to say it. Measured over
# the open population 2026-09-25 04:2xZ (Postgres regex on
# ``(above|below|over|under)\s*(_{2,}|\.{3,})``): 36 rows, and 33 of them are
# exactly three stock-ticker templates, eleven tickers each:
#
#     Meta (META) closes above ___ on September 25?
#     Will Meta (META) close above ___ end of September?
#     Will Meta (META) finish week of September 21 above___?
#
# Each becomes "How high will Meta (META) close on September 25?". "How high"
# asks for a LEVEL REACHED, so every rung under it reads as a floor — $710 ·
# 90%, $740 · 88% is "at least $710", "at least $740", exactly what the venue's
# member questions say ("Will Meta close above $710 on September 25?"). The
# heatmap card's own caption ("More likely than not: $740" — the highest rung
# at ≥50%) is only true under that reading, so title and caption now agree.
#
# Closed on purpose: only "above" (no live "below"/"over"/"under" row), only
# these three verb frames, and the subject must be a ``Name (TICKER)`` — the
# only subject the 33 have. "Amazon 2026 capex above ___?" has no verb to
# re-ask with and stays byte-identical, as does anything unmeasured.
_TICKER_SUBJECT = r"(?P<subject>[^?]+?\([A-Z][A-Z0-9.]{0,9}\))"

# The date slots are the measured forms and nothing looser: "September 25"
# (optionally ", 2026") after ``on`` / ``week of``, and a bare month
# (optionally a year) after ``end of``. A catch-all here reached "end of
# September or later?" in the control below.
_DAY = r"(?P<when>[A-Z][a-z]+ \d{1,2}(?:, \d{4})?)"
_MONTH = r"(?P<when>[A-Z][a-z]+(?: \d{4})?)"

_DIRECTIONAL_FRAMES = (
    (
        re.compile(
            r"\A" + _TICKER_SUBJECT + r"\s+closes\s+above\s*" + _BLANK
            + r"\s*on\s+" + _DAY + r"\s*\?\Z"
        ),
        "How high will {subject} close on {when}?",
    ),
    (
        re.compile(
            r"\AWill\s+" + _TICKER_SUBJECT + r"\s+close\s+above\s*" + _BLANK
            + r"\s*end\s+of\s+" + _MONTH + r"\s*\?\Z"
        ),
        "How high will {subject} close at the end of {when}?",
    ),
    (
        re.compile(
            r"\AWill\s+" + _TICKER_SUBJECT + r"\s+finish\s+week\s+of\s+"
            + _DAY + r"\s+above\s*" + _BLANK + r"\s*\?\Z"
        ),
        "How high will {subject} finish the week of {when}?",
    ),
)


def _rewrite_directional(name: str) -> str:
    """Turn "X closes above ___ on D?" into "How high will X close on D?".

    Returns ``name`` byte-identical unless one of the three measured frames
    matches the whole string.
    """
    stripped = name.strip()
    for pattern, template in _DIRECTIONAL_FRAMES:
        match = pattern.match(stripped)
        if match is not None:
            return template.format(**match.groupdict())
    return name


# --- the score-slot rule (the fourth half of #3513) ---------------------------
#
# The object-slot rule refuses "reach ___ Coding Arena Score" at its tail, and
# rightly: moving the blank's noun is not the same move as dropping it. But
# for this one family the noun phrase CAN move, because it names the scale the
# ladder is measured on. Photographed on Discover page one, 2026-09-26 23:38Z,
# 390px, inside the AI bundle:
#
#     Will any AI model reach ___ Coding Arena Score …    1560 · 36%
#
# Measured over the open population the same minute (Postgres regex, blank not
# at the end): exactly four rows carry "reach" + blank + "… Score", all four
# "Will any AI model reach ___ {Coding|Math|Overall} Arena Score by D?".
# Each becomes "What Coding Arena Score will any AI model reach by December
# 31?". The verb survives, so every rung still reads as the venue's own member
# question ("Will any AI model reach 1560 Coding Arena Score?") — a floor, the
# same reading "What will OpenAI's valuation hit" gives its rungs.
#
# Closed on purpose: only ``reach``, and the phrase after the blank must end
# in ``Score``. "Will Venezuelan crude oil production reach __ barrels per day
# in 2026?" is the control — "What barrels per day will …" is worse than the
# hole — and "hit ___ Billion views" never reaches this rule at all.
_SCORE_SLOT = re.compile(
    r"\AWill\s+(?P<subject>.+?)\s+reach\s*"
    + _BLANK
    + r"\s*(?P<scale>(?:[A-Z][A-Za-z]*\s+)*Score)\s+(?P<tail>.+?)\s*\?\Z"
)


def _rewrite_score_slot(name: str) -> str:
    """Turn "Will X reach ___ Arena Score by D?" into "What Arena Score will X reach by D?".

    Returns ``name`` byte-identical unless the whole shape matches and the
    tail opens with one of the object-slot rule's measured prepositions.
    """
    match = _SCORE_SLOT.match(name.strip())
    if match is None:
        return name

    tail = match.group("tail")
    if tail.split()[0].lower() not in _OBJECT_SLOT_TAIL_OPENERS:
        return name

    return f"What {match.group('scale')} will {match.group('subject')} reach {tail}?"


# --- the question-colon rule (#10240) -----------------------------------------
#
# Not a blank at all: Polymarket writes some game props as the member question
# glued to the event title with a bare colon. Gamma, 2026-10-02 22:10Z,
# ``futures_markets.id = 63854825`` (``group_id polymarket:1113712``):
#
#     question       = "Will the game go to extra innings?: New York Yankees vs. Tampa Bay Rays"
#     groupItemTitle = "Extra Innings"
#     event title    = "New York Yankees vs. Tampa Bay Rays"
#
# Measured the same minute: 8 open markets carry ``?:`` in ``name``, every one
# polymarket, every one this extra-innings shape. The card read "innings?:".
# Each becomes "Will the game go to extra innings? — New York Yankees vs. Tampa
# Bay Rays": the venue's question and both clubs, word for word and in the
# venue's order, with one deliberate separator where the colon was.
#
# Closed on purpose: exactly one ``?:``, a question before it with no blank in
# it, and a tail that is a matchup (``A vs. B`` / ``A vs B``) with no question
# mark of its own. A ``?:`` in any other position, or a tail that is not two
# sides of a game, has not been read and stays byte-identical.
_QUESTION_COLON_SEPARATOR = " — "

_QUESTION_COLON = re.compile(
    r"\A(?P<question>[^?]+\?):\s+(?P<matchup>[^?]+?\S\s+vs\.?\s+\S[^?]*?)\s*\Z"
)


def rewrite_question_colon_display(name: str | None) -> str | None:
    """Turn "Will the game go to extra innings?: A vs. B" into "… innings? — A vs. B".

    Returns ``name`` byte-identical unless the whole shape matches and the
    question half carries no template blank (a blanked question here is a
    shape nobody has read, so it keeps what the reader sees today).

    Public on purpose, and the ONLY rule of this module that is: the search
    formatter (`routes/events.py::_format_futures_for_search`) applies this one
    rule to its final name and nothing else, so a search card stops printing
    "innings?:" without also inheriting the four blank-template rules below,
    which search has never applied (#10240 review, 2026-10-03).
    """
    if not name:
        return name

    match = _QUESTION_COLON.match(name.strip())
    if match is None:
        return name

    question = match.group("question")
    if re.search(_BLANK, question):
        return name

    return f"{question}{_QUESTION_COLON_SEPARATOR}{match.group('matchup')}"


# #13089: these two boards grade different outcomes if the election call and
# inauguration disagree. Keep the venue rules visible in the market title.
PRESIDENTIAL_INAUGURATION_2029_ID = 108326
PRESIDENTIAL_ELECTION_CALL_2028_ID = 112897

# #13872: snow in New York on Christmas read 22% in one market and 9% in the other.
# Both can be right: a trace of snow is a yes under the first market's rules and a no
# under the second's. Each title says which snow it counts (839: A), in its first
# words: a phone list cuts a long title at the end.
NYC_SNOW_ANY_TRACE_ID = 70170353
SNOW_BY_CITY_TENTH_INCH_ID = 72427739

# Single source of truth for futures whose reader-facing display title differs
# from `FuturesMarket.name` in storage; search reads this alongside `name`
# (#14459) so typing a market's shown title finds it.
FUTURES_READER_NAME_OVERRIDES: tuple[tuple[int, str, str], ...] = (
    (
        PRESIDENTIAL_INAUGURATION_2029_ID,
        "kalshi",
        "Who will be inaugurated U.S. president in 2029?",
    ),
    (
        NYC_SNOW_ANY_TRACE_ID,
        "kalshi",
        "Will NYC get even a trace of snow on Christmas?",
    ),
    (
        SNOW_BY_CITY_TENTH_INCH_ID,
        "polymarket",
        "Where will it snow at least 0.1 inch on Christmas?",
    ),
)

_CONTIGUOUS_ALNUM_RUN = re.compile(r"[0-9A-Za-z]{3,}")


def _term_matches_override_title(
    raw_term: str, title: str, *, allow_prefix: bool = False
) -> bool:
    """Return True when ``raw_term`` matches ``title`` at a word start/boundary."""
    term = (raw_term or "").strip().rstrip("?,!")
    if not term or not any(ch.isalnum() for ch in term):
        return False
    is_short_or_punct = _CONTIGUOUS_ALNUM_RUN.search(term) is None
    if allow_prefix or is_short_or_punct:
        pattern = r"(?:^|[^0-9A-Za-z])" + re.escape(term)
    else:
        pattern = r"(?:^|[^0-9A-Za-z])" + re.escape(term) + r"(?:$|[^0-9A-Za-z])"
    return re.search(pattern, title, re.IGNORECASE) is not None


def matching_reader_name_overrides(
    expanded: list[tuple[str, str | None]],
    *,
    allow_prefix: bool = False,
) -> list[tuple[int, str]]:
    """Return ``(market_id, source)`` for reader-name overrides matching ``expanded``."""
    if not expanded:
        return []
    matches: list[tuple[int, str]] = []
    for market_id, source, reader_name in FUTURES_READER_NAME_OVERRIDES:
        if all(
            _term_matches_override_title(term, reader_name, allow_prefix=allow_prefix)
            or (
                exp is not None
                and _term_matches_override_title(
                    exp, reader_name, allow_prefix=allow_prefix
                )
            )
            for term, exp in expanded
        ):
            matches.append((market_id, source))
    return matches


def futures_reader_name(market) -> str | None:
    market_id = getattr(market, "id", None)
    market_source = getattr(market, "source", None)
    for override_id, override_source, reader_name in FUTURES_READER_NAME_OVERRIDES:
        if market_id == override_id and market_source == override_source:
            return reader_name
    return market.name


def clean_market_display_name(name: str | None) -> str | None:
    """Return ``name`` with Polymarket's template blank gone.

    "Netanyahu out by...?"                     -> "Netanyahu out?"
    "Kraken IPO by ___ ?"                      -> "Kraken IPO?"
    "GPT-5.5 released on...?"                  -> "GPT-5.5 released?"
    "Will EUR/USD hit __ in 2026?"             -> "What will EUR/USD hit in 2026?"
    "What will Gold (GC) hit__ by end of December?"
                                               -> "What will Gold (GC) hit by end of December?"

    "Meta (META) closes above ___ on September 25?"
                                               -> "How high will Meta (META) close on September 25?"
    "Will any AI model reach ___ Coding Arena Score by December 31?"
                                               -> "What Coding Arena Score will any AI model reach by December 31?"
    "Will the game go to extra innings?: New York Yankees vs. Tampa Bay Rays"
                                               -> "Will the game go to extra innings? — New York Yankees vs. Tampa Bay Rays"

    Anything this module does not positively recognise is returned UNCHANGED
    and byte-identical — including ``None``, the empty string, a name with no
    blank at all, an adjective-slot blank, and a directional "above" blank
    with no price verb ("Amazon 2026 capex above ___?").
    """
    if not name:
        return name

    # Five rules in order, each returning its input byte-identical when it
    # does not recognise the shape. They cannot both fire: the trailing rule
    # only returns a changed string with the blank already gone, and the
    # object-slot and directional patterns each require one. The directional
    # frames need "above" before the blank, which neither earlier rule accepts,
    # and the score slot needs "reach", which none of the other three accepts.
    # The question-colon rule refuses any blank, and the four blank rules all
    # anchor on a name that ENDS in "?", which a "?: A vs. B" name never does.
    return rewrite_playoff_round_shorthand(
        rewrite_question_colon_display(
            _rewrite_score_slot(
                _rewrite_directional(_rewrite_object_slot(_strip_trailing_blank(name)))
            )
        )
    )


def _trailing_blank_parts(name: str) -> tuple[str, str, str] | None:
    """``(head, preposition, question_mark)`` when the trailing rule fires, else None.

    Split out of :func:`_strip_trailing_blank` for #6470, which needs the WORD
    this rule deletes rather than the string it leaves behind. One grammar with
    two readers rather than two grammars: a name whose blank is stripped here
    and a name whose deadline is named there are by construction the same set,
    so the caption can never restore a preposition the title still carries.
    """
    stripped = name.rstrip()
    match = _TRAILING_BLANK.search(stripped)
    if match is None:
        return None

    head = stripped[: match.start()].rstrip()
    lowered = head.lower()
    for preposition in _STRIPPABLE_PREPOSITIONS:
        if lowered.endswith(" " + preposition):
            head = head[: -(len(preposition) + 1)].rstrip()
            break
    else:
        # A blank we recognise governed by a word we have not measured. Leave
        # the name alone rather than guess: "X above?" reads worse than the
        # blank it replaced.
        return None

    head = head.rstrip(" ,;:-")
    if not head:
        # The question was nothing but a preposition and a blank. Nothing here
        # is better than an empty headline.
        return None

    return head, preposition, match.group(1) or ""


def _strip_trailing_blank(name: str) -> str:
    """The trailing-blank rule: drop the blank AND the preposition governing it."""
    parts = _trailing_blank_parts(name)
    if parts is None:
        return name
    head, _preposition, question_mark = parts
    return head + question_mark


def elided_trailing_preposition(name: str | None) -> str | None:
    """The preposition :func:`clean_market_display_name` DELETES, or ``None``.

    "Anthropic IPO by __?"              -> "by"
    "GPT-5.5 released on...?"           -> "on"
    "Amazon 2026 capex above ___?"      -> None   (not a strippable word)
    "Will Trump issue rebates by Election Day?"
                                        -> None   (no blank: nothing is elided)

    #6470 — this is the VENUE telling us what its outcome list means. Polymarket
    writes the group template as the market name and the members fill the slot,
    so "… by <blank>?" with a dated leg is that venue's own statement that the
    leg is a DEADLINE and not a window. That is the notice-26/27 standard —
    membership read off the venue's structure — rather than a guess from the
    shape of the label, which cannot tell "by December 31" from "during
    December" and must therefore stay silent.

    Returns the preposition exactly as it appears in
    :data:`_STRIPPABLE_PREPOSITIONS` (lower case), and ``None`` for every name
    this module leaves byte-identical. A caller may only act on a word it has
    reasoned about: the list is closed, but this function does NOT rank its
    members, so a caller wanting deadline semantics tests for ``"by"`` itself.
    """
    if not name:
        return None
    parts = _trailing_blank_parts(name)
    return None if parts is None else parts[1]


def clean_served_questions(payload):
    """Apply :func:`clean_market_display_name` to every ``"q"`` in a category payload.

    #10084: the market page (``routes/futures.py``) and Discover
    (``routes/feed.py``) already serve the cleaned title, but the politics,
    economics and weather category pages served ``market.name`` raw as ``q``,
    so the card asked "Will US withdraw from NATO by...?" while the page it
    opens asked "Will US withdraw from NATO?". Nine rows across the three
    pages, measured 2026-10-01 15:58Z.

    Applied once, to the FINISHED response, on purpose: every internal step
    that keys on ``q`` (the economics/weather dedup, the politics headline
    pick) still sees the stored name byte-identical, so this changes the words
    a reader sees and no decision about which rows appear. ``q`` in these
    payloads is only ever a market question; any other key is untouched.
    Mutates in place and returns ``payload`` so a builder can ``return`` it.
    """
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key == "q" and isinstance(value, str):
                payload[key] = clean_market_display_name(value)
            else:
                clean_served_questions(value)
    elif isinstance(payload, list):
        for item in payload:
            clean_served_questions(item)
    return payload


_UNDERSCORE_BLANK = re.compile(r"_{2,}")
_ELLIPSIS_BLANK = re.compile(r"(?:\.{3,}|…)")
_ANY_TEMPLATE_BLANK = re.compile(r"(?:_{2,}|\.{3,}|…)")
_LOW_DIRECTION_WORDS = frozenset({"below", "under", "at most"})
_NON_FILLER_OUTCOMES = frozenset({"yes", "no", "other"})
_LEADING_FILLER_WORDS = ("by", "on", "at", "through", "as", "at least", "at most", "above", "below", "over", "under")

_BARE_HIT_SLOT = re.compile(
    r"\A(?!(?:Will|What\s+will)\b)(?P<subject>.+?)\s+hit\s*" + _ANY_TEMPLATE_BLANK.pattern + r"\s*(?P<tail>.*?)\s*\?\Z",
    re.IGNORECASE,
)
_NO_VERB_DIRECTIONAL = re.compile(
    r"\A(?!(?:Will|What\s+will)\b)(?P<subject>.+?)\s+(?P<comp>above|over|at\s+least|below|under|at\s+most)\s*"
    + _ANY_TEMPLATE_BLANK.pattern
    + r"\s*(?P<tail>.*?)\s*\?\Z",
    re.IGNORECASE,
)
_LEADING_COUNT_BLANK = re.compile(
    r"\AWill\s+" + _ANY_TEMPLATE_BLANK.pattern + r"\s+(?P<noun>\S+)\s+(?P<rest>.+?)\s*\?\Z"
)
_VERB_COUNT_BLANK = re.compile(
    r"\AWill\s+(?P<subject>.+?)\s+(?P<verb>reach|go\s+down\s+on)\s+"
    + _ANY_TEMPLATE_BLANK.pattern
    + r"\s+(?P<unit>(?:barrels(?:\s+per\s+day)?|\S+))\s+(?P<tail>(?:in|by|on|before|during|through)\b.+?)\s*\?\Z"
)
_TRAILING_TEMPLATE_ELLIPSIS = re.compile(
    r"(?:\s*(?:\.{3,}|…)\s*)(\??)\s*(\([^()]+\))?\s*\Z"
)
_CONTAINS_TRAILING_ELLIPSIS = re.compile(
    r"\A(?P<subject>.+?)\s+contains\s*(?:\.{3,}|…)\s*(\??)\s*(\([^()]+\))?\s*\Z",
    re.IGNORECASE,
)


def _normalize_question_spacing(text: str) -> str:
    collapsed = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s+\?", "?", collapsed)


_UPPER_COMPARE_PREPS = ("at least", "above", "over")
_LOWER_COMPARE_PREPS = ("at most", "below", "under")
_UPPER_FILLER_SUFFIX_RE = re.compile(
    r"(?:\s*\+|\s+or\s+(?:above|more|higher))\s*\Z", re.IGNORECASE
)
_LOWER_FILLER_SUFFIX_RE = re.compile(
    r"\s+or\s+(?:below|less|lower|under)\s*\Z", re.IGNORECASE
)
_UPPER_FILLER_PREFIX_RE = re.compile(
    r"^(?:more\s+than|at\s+least|above|over|>=|>)\s+", re.IGNORECASE
)
_LOWER_FILLER_PREFIX_RE = re.compile(
    r"^(?:less\s+than|at\s+most|below|under|<=|<)\s+", re.IGNORECASE
)


def _ends_with_phrase(before_low: str, phrase: str) -> bool:
    return before_low == phrase or before_low.endswith(" " + phrase)


def _trim_duplicate_filler_prefix(before_text: str, filler: str) -> str:
    before_low = before_text.rstrip().lower()
    adj = filler.strip()
    for word in sorted(_LEADING_FILLER_WORDS, key=len, reverse=True):
        if _ends_with_phrase(before_low, word) and adj.lower().startswith(word + " "):
            adj = adj[len(word) + 1 :].strip()
            break
    if any(_ends_with_phrase(before_low, p) for p in _UPPER_COMPARE_PREPS):
        no_prefix = _UPPER_FILLER_PREFIX_RE.sub("", adj).strip()
        if no_prefix:
            adj = no_prefix
        stripped = _UPPER_FILLER_SUFFIX_RE.sub("", adj).strip()
        if stripped:
            adj = stripped
    elif any(_ends_with_phrase(before_low, p) for p in _LOWER_COMPARE_PREPS):
        no_prefix = _LOWER_FILLER_PREFIX_RE.sub("", adj).strip()
        if no_prefix:
            adj = no_prefix
        stripped = _LOWER_FILLER_SUFFIX_RE.sub("", adj).strip()
        if stripped:
            adj = stripped
    return adj


def _strip_or_fill_trailing_ellipsis(
    text: str,
    *,
    filler: str,
    usable_filler: bool,
    fill_single: bool,
) -> str:
    """Resolve trailing ``...`` / ``…`` blanks (including Unicode ``…`` and trailing parens)."""
    stripped = text.strip()
    m_trail = _TRAILING_TEMPLATE_ELLIPSIS.search(stripped)
    if m_trail is None:
        return text

    prefix = stripped[: m_trail.start()].rstrip(" ,;:-")
    q_mark = m_trail.group(1) or ""
    paren = (m_trail.group(2) or "").strip()
    if not prefix:
        return text

    # Check if the trailing ellipsis is governed by a measured preposition.
    matched_prep: str | None = None
    lowered = prefix.lower()
    for prep in _STRIPPABLE_PREPOSITIONS:
        if lowered.endswith(" " + prep):
            matched_prep = prep
            break

    if matched_prep is not None:
        if fill_single and usable_filler:
            adj_filler = _trim_duplicate_filler_prefix(prefix, filler)
            if adj_filler:
                out = f"{prefix} {adj_filler}{q_mark or '?'}"
                return _normalize_question_spacing(f"{out} {paren}" if paren else out)
        head = prefix[: -(len(matched_prep) + 1)].rstrip(" ,;:-")
        if head:
            out = f"{head}{q_mark or '?'}"
            return _normalize_question_spacing(f"{out} {paren}" if paren else out)

    m_contains = _CONTAINS_TRAILING_ELLIPSIS.match(stripped)
    if m_contains is not None:
        subj = m_contains.group("subject").strip()
        c_paren = (m_contains.group(3) or "").strip()
        out = f"What will {subj} contain?"
        return _normalize_question_spacing(f"{out} {c_paren}" if c_paren else out)

    # Otherwise drop only the ellipsis dots before the question mark (e.g. "take place...?").
    out = f"{prefix}{q_mark or '?'}"
    return _normalize_question_spacing(f"{out} {paren}" if paren else out)


def fill_underscore_blanks(
    name: str | None,
    lead_outcome_name: str | None = None,
    *,
    outcome_count: int | None = None,
    single_row: bool = False,
) -> str | None:
    """Eliminate remaining template blanks (``__`` / ``___`` / ``...`` / ``…``) at display boundaries.

    When a market represents a single shown level/deadline (``single_row=True`` or
    ``outcome_count == 1`` with a non-boolean ``lead_outcome_name``), substitutes the
    level/deadline into the blank so the row states what its number belongs to
    ("OpenAI IPO closing market cap above $800B?",
    "US x Iran Effective Ceasefire begins by December 31? (2 week pause)").
    When a market lists multiple levels/deadlines (or lacks a usable label), rewrites
    templates into blank-free open questions that agree with every shown outcome row.
    """
    if not name or not _ANY_TEMPLATE_BLANK.search(name):
        return name

    filler = (lead_outcome_name or "").strip()
    usable_filler = bool(filler) and filler.lower() not in _NON_FILLER_OUTCOMES
    fill_single = bool(single_row or outcome_count == 1)

    if _TRAILING_TEMPLATE_ELLIPSIS.search(name.strip()):
        resolved_ellipsis = _strip_or_fill_trailing_ellipsis(
            name,
            filler=filler,
            usable_filler=usable_filler,
            fill_single=fill_single,
        )
        if resolved_ellipsis != name:
            return resolved_ellipsis

    if fill_single and usable_filler and _UNDERSCORE_BLANK.search(name):
        m_blank = _UNDERSCORE_BLANK.search(name)
        adj_filler = (
            _trim_duplicate_filler_prefix(name[: m_blank.start()], filler)
            if m_blank is not None
            else filler
        )
        if adj_filler:
            substituted = _UNDERSCORE_BLANK.sub(f" {adj_filler} ", name, count=1)
            if not _ANY_TEMPLATE_BLANK.search(substituted):
                return _normalize_question_spacing(substituted)

    stripped = name.strip()

    m_hit = _BARE_HIT_SLOT.match(stripped)
    if m_hit is not None:
        tail = m_hit.group("tail").strip()
        if not tail or tail.split()[0].lower() in _OBJECT_SLOT_TAIL_OPENERS:
            head = f"What will {m_hit.group('subject').strip()} hit"
            return _normalize_question_spacing(f"{head} {tail}?" if tail else f"{head}?")

    m_dir = _NO_VERB_DIRECTIONAL.match(stripped)
    if m_dir is not None and not re.search(r"\b(?:closes|close|finish|finishes)\Z", m_dir.group("subject").strip(), re.IGNORECASE):
        comp_norm = re.sub(r"\s+", " ", m_dir.group("comp").strip().lower())
        q_word = "How low" if comp_norm in _LOW_DIRECTION_WORDS else "How high"
        subj = m_dir.group("subject").strip()
        tail = m_dir.group("tail").strip()
        return _normalize_question_spacing(
            f"{q_word} will {subj} go {tail}?" if tail else f"{q_word} will {subj} go?"
        )

    m_lead_cnt = _LEADING_COUNT_BLANK.match(stripped)
    if m_lead_cnt is not None:
        return _normalize_question_spacing(
            f"How many {m_lead_cnt.group('noun')} will {m_lead_cnt.group('rest')}?"
        )

    m_verb_cnt = _VERB_COUNT_BLANK.match(stripped)
    if m_verb_cnt is not None:
        verb_raw = re.sub(r"\s+", " ", m_verb_cnt.group("verb").strip().lower())
        verb_inf = "go down" if verb_raw.startswith("go down") else verb_raw
        return _normalize_question_spacing(
            f"How many {m_verb_cnt.group('unit')} will {m_verb_cnt.group('subject').strip()} "
            f"{verb_inf} {m_verb_cnt.group('tail').strip()}?"
        )

    if _UNDERSCORE_BLANK.search(stripped):
        cleaned = _UNDERSCORE_BLANK.sub(" ", stripped)
        return _normalize_question_spacing(cleaned)

    return name


def fill_market_display_name_blank(
    name: str | None,
    lead_outcome_name: str | None = None,
    *,
    outcome_count: int | None = None,
    single_row: bool = False,
) -> str | None:
    """Apply :func:`clean_market_display_name` and then eliminate remaining ``__``/``___``/``...``/``…`` blanks."""
    if not name:
        return name

    filler = (lead_outcome_name or "").strip()
    usable_filler = bool(filler) and filler.lower() not in _NON_FILLER_OUTCOMES
    fill_single = bool(single_row or outcome_count == 1)

    # On single-row / single-level cards, fill the blank in place BEFORE
    # `clean_market_display_name` strips the governing preposition ("by...?")
    # or turns directional frames into open "How high..." questions.
    if fill_single and usable_filler and _ANY_TEMPLATE_BLANK.search(name):
        filled_raw = fill_underscore_blanks(
            name,
            lead_outcome_name=filler,
            outcome_count=outcome_count,
            single_row=True,
        )
        if filled_raw and not _ANY_TEMPLATE_BLANK.search(filled_raw):
            return rewrite_playoff_round_shorthand(
                rewrite_question_colon_display(filled_raw)
            )

    cleaned = clean_market_display_name(name)
    return fill_underscore_blanks(
        cleaned,
        lead_outcome_name=lead_outcome_name,
        outcome_count=outcome_count,
        single_row=single_row,
    )


fill_template_blanks = fill_market_display_name_blank

"""Server-side composition for Discover comparison bundles."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Optional

from app.utils.congress_control_story import (
    US_CONGRESS_CONTROL_QUESTION,
    US_CONGRESS_CONTROL_TITLE,
    congress_control_bundle_members,
    congress_control_story_key_for_item,
    has_congress_control_story_prefix,
    is_congress_control_story_key,
)
from app.utils.container_presentation import container_public_href
from app.utils.deadline_family_story import (
    is_deadline_family_story_key,
    verify_and_select_deadline_family,
)
from app.utils.discover_card_archetypes import _outcomes_are_all_date_buckets
from app.utils.feed_market_quality import GOLF_TOURNAMENT_STORY_PREFIX
from app.utils.feed_market_quality import is_non_price_commodity_market
from app.utils.feed_market_quality import UFC_EVENT_STORY_PREFIX
from app.utils.feed_market_quality import _story_key as compute_story_key
from app.utils.feed_market_quality import classify_market_quality
from app.utils.feed_market_quality import golf_tournament_display_name
from app.utils.feed_market_quality import oscars_award_slot
from app.utils.feed_market_quality import oscars_market_rank_key
from app.utils.feed_market_quality import ufc_event_display_name
from app.utils.lopsided_group_guard import (
    ALL_CALL_217_TRAITS,
    TraitHit,
    repair_lopsided_group,
)
from app.utils.market_display_name import (
    _ANY_TEMPLATE_BLANK,
    fill_market_display_name_blank,
)

logger = logging.getLogger(__name__)

PUBLIC_COMPARISON_BUNDLE_THEMES = {
    "ipo_valuation",
    "commodity_ranges",
    "rotten_tomatoes_scores",
    "weather_distributions",
}

# Theme-grouping: authored display labels per story_key (see
# feed_market_quality._story_key for the full key vocabulary). A feed that
# scatters N same-story markets across separate cards is folded into ONE
# expandable theme bundle instead.
#
# Queue 307 generalized this from a two-key geopolitics ALLOWLIST to an
# eligibility predicate over ANY story_key. This map is now presentation only:
# an unlisted key still bundles, it just renders a derived title (and logs once
# so the unnamed key surfaces in ops). Adding a label here is never required to
# make a story fold — it only makes it read better.
AUTHORED_STORY_TITLES = {
    # Geopolitics (the original slice-1 pair — labels intentionally unchanged).
    "story:middle_east_conflict": "Middle East",
    "story:russia_ukraine": "Russia–Ukraine",
    # Politics / government
    "story:us_2028_election": "2028 Election",
    "story:regional_us_elections": "US Local Elections",
    # #1885. "State Races" rather than "US State Races" — the feed's US-default
    # voice, matching "Washington Power" beside it. "Around the World" rather
    # than a literal "Foreign Local Elections": the family is Brazilian state
    # governors, Taiwanese county magistrates and Russian oblast parliaments, and
    # naming the mechanism ("sub-national", "foreign local") describes our
    # taxonomy rather than the reader's interest.
    "story:us_state_races": "State Races",
    "story:foreign_local_elections": "Elections Around the World",
    "story:us_federal_power": "Washington Power",
    "story:us_government_stakes": "Government Stakes",
    # Economics / markets
    "story:macro_rates": "Fed & Rates",
    "story:oil": "Oil",
    "story:single_stock_earnings": "Earnings",
    "story:ipo_markets": "IPOs",
    "story:spacex_ipo": "SpaceX IPO",
    # Tech / science
    "story:ai": "AI",
    "story:spacex_launches": "SpaceX Launches",
    "story:aliens_disclosure": "Aliens & UFOs",
    # Culture / entertainment
    "story:major_entertainment_events": "Awards Season",
    "story:oscars": "Oscars",
    "story:grammys": "Grammys",
    "story:emmys": "Emmys",
    "story:golden_globes": "Golden Globes",
    "story:met_gala": "Met Gala",
    "story:music_charts": "Music Charts",
    "story:billboard_hot100": "Billboard Hot 100",
    "story:billboard_200": "Billboard 200",
    "story:spotify_charts": "Spotify Charts",
    "story:drake_iceman": "Drake",
    # Sport
    "story:fifa_world_cup": "World Cup",
    "story:basketball_finals_path": "NBA Finals",
    "story:ufc_events": "UFC",
    "story:grand_slam_tennis": "Grand Slam Tennis",
    "story:golf_truist_championship": "Truist Championship",
}

# Back-compat alias: slice 1 shipped this name and it is the geopolitics subset.
GEOPOLITICS_STORY_KEYS = {
    key: AUTHORED_STORY_TITLES[key]
    for key in ("story:middle_east_conflict", "story:russia_ukraine")
}

# Tokens that must render upper-case in a derived title ("us_2028_election" ->
# "2028 Election", "ai" -> "AI"). Keep lower-cased keys.
#
# ── THE LEAGUE HALF IS THE HOUSE SPELLING, NOT A SECOND OPINION (#5736) ───────
#
# `title_word` also cases the SEARCH entity header, which is the reader's own
# query, so a league missing from this set is served back garbled: `atp` ->
# `Atp`, `pga` -> `Pga`, `mma` -> `Mma` — the last being Alex's bug report 145
# (#1938) verbatim. The first half of #5736 stopped `.title()` un-doing a reader
# who typed `NFL`; this is its named remainder, the reader who typed lower case.
#
# The tokens below are not a fresh judgement call about capitalisation. They are
# the league codes `detect_league` (`futures_categorization.py`) already returns
# in upper case, so the site spells them this way on every other surface and the
# search header was the one place that disagreed. The words in that vocabulary
# that are ENGLISH WORDS rather than acronyms are deliberately left out —
# `awards`, `boxing`, `rugby` must not be shouted at a reader who types them —
# and so are the ambiguous short ones: `liv` (LIV Golf, but also Liv/Liverpool),
# `lol`, `dota`, `europa`. `ncaa`, `psg` and `fiba` are not league codes but are
# unambiguous and were typed on production; `fiba` and `psg` appear in the logged
# queries below. Anything added here must be a token no reader could mean as a
# word.
#
# REACH, MEASURED BEFORE WIDENING (2026-09-20, `artifacts-lane1b-411/`) — the
# after-check on the first half said this set is shared with Discover's bundle
# titles and so needed measuring rather than a one-line edit. It does not move
# them: all 27 literal story keys `_story_key` can mint are named in
# `AUTHORED_STORY_TITLES` or `NEUTRAL_STORY_TITLES`, none contains one of these
# tokens, and every served title is byte-identical across the change. The golf
# case the after-check called out by name — `bmw_pga_championship`, whose DERIVED
# string does move — is the proof rather than the exception: that string is never
# served, because `story_family_label` cuts the tournament verbatim out of the
# venue's own name ("BMW PGA Championship", unchanged). Pinned by
# `test_search_entity_header_is_the_readers_own_words_5736.py`.
_TITLE_ACRONYMS = {
    "ai", "us", "usa", "uk", "eu", "un", "ipo", "ufo", "ufc", "nba", "wnba",
    "nfl", "mlb", "nhl", "cpi", "ppi", "wti", "ecb", "fbi", "gdp", "tv",
    # League and governing-body codes — the `detect_league` vocabulary.
    "afl", "atp", "cfl", "csgo", "epl", "fiba", "icc", "ipl", "lpga", "mls",
    "mma", "nascar", "ncaa", "ncaab", "ncaaf", "nrl", "nwsl", "pdc", "pga",
    "psg", "ucl", "wncaab", "wta", "xfl",
}

# ── A KEY THAT NAMES OUR RANKING IS NOT A NAME FOR THE READER'S SPORT (#6941) ─
#
# Three of the keys `_story_key` can mint describe how WE score a market, not
# what it is about: `niche_low_signal_sports`, `minor_soccer_leagues`,
# `daily_equity_direction`. Un-slugified they read "Niche Low Signal Sports",
# "Minor Soccer Leagues", "Daily Equity Direction" — and both surfaces that head
# a group with this vocabulary print the string verbatim, so a darts fan
# searching "darts" was headed NICHE LOW SIGNAL SPORTS and a search for "Chiefs"
# put MINOR SOCCER LEAGUES over Lamontville Golden Arrows vs. Kaizer Chiefs, one
# of the biggest clubs in Africa in its country's top flight. "Niche", "low
# signal" and "minor" are our ranking's opinion of a market's pull, not a fact
# about the competition, and "equity direction" is desk jargon (notice 34).
#
# THEY GET A NEUTRAL DISPLAY NAME AND DELIBERATELY NOT AN AUTHORED ONE. A key in
# `AUTHORED_STORY_TITLES` is a claim that the family is one story we can also ask
# one sentence about, and these three are not: the first spans darts, snooker and
# esports, the second spans every league outside the named tier. So the name goes
# here and the question resolution below is left exactly as it was — `authored`
# is still the only source that pre-empts a family's own shared phrase, and the
# `story_title` tier still fires for these keys, so what folds on Discover today
# folds on Discover after this, with the neutral noun in the sentence instead of
# the verdict. Nothing about scoring, eligibility or ordering reads either map.
#
# Dropping the family instead was measured and rejected: `/search?q=darts` serves
# this key as its ONLY family (production, 2026-09-18 23:18Z), so failing closed
# empties the answers block outright, and a family's headline need not be inside
# the flat `futures` slice — for "Chiefs", member 61290314 is not — so the drop
# would take a market off the page rather than un-scaffold it.
NEUTRAL_STORY_TITLES = {
    "story:niche_low_signal_sports": "Other Sports",
    "story:minor_soccer_leagues": "Soccer",
    "story:daily_equity_direction": "Daily Market Moves",
}

# One structured log line per unknown story_key per PROCESS lifetime, so a newly
# minted key surfaces in ops without spamming every feed request.
_UNKNOWN_STORY_KEYS_LOGGED: set[str] = set()


def title_word(word: str) -> str:
    """One word of a display title, cased the house way.

    Lifted verbatim out of `_derive_story_title`'s loop (#5736) so the search
    entity-family header can share it rather than mint a fifth casing rule —
    the same argument as #6941. Three properties, and the third is the one that
    makes it safe on text a PERSON typed rather than on a slug we minted:

      * a known acronym renders upper (`ufc` -> `UFC`);
      * a digit-only token is left alone (`331` -> `331`);
      * everything else has its FIRST letter up-cased and **the rest left
        exactly as written**.

    So it never lowercases anything: `NFL` stays `NFL`, `McIlroy` stays
    `McIlroy`, `US Open`'s `US` stays `US`. `str.title()` — which is what the
    search header used — destroys all three, handing a reader back a worse
    version of their own query.
    """
    if word.lower() in _TITLE_ACRONYMS:
        return word.upper()
    if word.isdigit():
        return word
    return word[:1].upper() + word[1:]


def _derive_story_title(story_key: str) -> str:
    """Human title for an unauthored story_key (``story:macro_rates`` -> ``Macro Rates``)."""
    slug = story_key.split(":", 1)[-1]
    words = [w for w in slug.replace("-", "_").split("_") if w]
    if not words:
        return "Related markets"
    return " ".join(title_word(w) for w in words)


def _resolve_story_title(story_key: str) -> tuple[str, str]:
    """``(label, title_source)`` — source ``authored``/``neutral``/``fallback``.

    ``neutral`` is the #6941 tier above: a display name for a key that names our
    own ranking. It is NOT ``authored`` on purpose — see `NEUTRAL_STORY_TITLES`
    — and every reader of this function treats it exactly as it treats
    ``fallback``, so naming one of these keys moves a string and nothing else.
    """
    if is_congress_control_story_key(story_key):
        return US_CONGRESS_CONTROL_TITLE, "authored"
    authored = AUTHORED_STORY_TITLES.get(story_key)
    if authored:
        return authored, "authored"
    neutral = NEUTRAL_STORY_TITLES.get(story_key)
    if neutral:
        return neutral, "neutral"
    if story_key not in _UNKNOWN_STORY_KEYS_LOGGED:
        _UNKNOWN_STORY_KEYS_LOGGED.add(story_key)
        logger.info(
            "discover_bundle: unknown story_key fallback",
            extra={"story_key": story_key},
        )
    return _derive_story_title(story_key), "fallback"


# ── A GROUP'S REASON IS ITS SHARED QUESTION (D1 clause c, #4066) ─────────────
#
# Seven of the twenty items served on production 2026-09-08 21:07Z were bundles,
# and every one of them gave the same reason: "2 related markets", "3 related
# markets", "4 related markets" — rendered on the card as "· 2 related". That is
# a count of inventory. It tells a reader how many rows are behind a chevron and
# nothing about why the rows belong together, which is the only thing that makes
# a group worth a slot instead of its members taking their own.
#
# The plan Alex commissioned puts it exactly: "'Awards Season · 5 related' is
# navigation. 'Which of this month's releases is best positioned for awards
# attention?' is an editorial question." Rulings 143/145 want the same thing.
#
# So each story family gets ONE authored sentence, phrased as the question its
# members are all answers to. Authored rather than derived because the shared
# question is an editorial judgement about a family — "Middle East" covers
# ceasefires, strikes and hostage releases, and no token-overlap heuristic
# recovers "Where is the Middle East conflict heading?" from those names.
#
# A family with no authored question falls back to the phrase its members
# literally share (the awards path's `_derive_race_label`); a family with
# neither shares no question we can state, and does not get a bundle slot — its
# members compete individually, which is where they were before folding.
AUTHORED_STORY_QUESTIONS = {
    # Geopolitics
    "story:middle_east_conflict": "Where is the Middle East conflict heading?",
    "story:russia_ukraine": "How does the war in Ukraine end?",
    # Politics / government
    "story:us_2028_election": "Who wins in 2028?",
    "story:regional_us_elections": "Who wins this year's US local races?",
    "story:us_state_races": "Who wins the big state races?",
    "story:foreign_local_elections": "Who wins the elections nobody is covering?",
    "story:us_federal_power": "Who holds power in Washington?",
    "story:us_government_stakes": "What is Washington about to do?",
    # Economics / markets
    "story:macro_rates": "What does the Fed do next?",
    "story:oil": "Where is the oil price going?",
    "story:single_stock_earnings": "Who beats their earnings number?",
    "story:ipo_markets": "Who goes public, and at what valuation?",
    "story:spacex_ipo": "Does SpaceX go public, and at what valuation?",
    # Tech / science
    # #8742: this was "Which AI model comes out on top?", which is true of the
    # leaderboard rows and false of most of the family. `_story_key` mints this key
    # for 318 open markets (2026-09-25): OpenAI's valuation, devices, lawsuits and
    # bankruptcy, model release dates, token prices, and the leaderboards. Page one
    # served "Will Tristan Buckmaster sue OpenAI or Bubeck?" under it. Membership
    # is left alone (the story cap of 2 holds the family in check, and narrowing it
    # would release ~170 rows to compete as single cards); the sentence is
    # rewritten to be true of every member, which is how `story:ufc_events` was
    # repaired.
    "story:ai": "What happens next in AI?",
    "story:spacex_launches": "What does SpaceX launch next?",
    "story:aliens_disclosure": "Does anyone confirm we are not alone?",
    # Culture / entertainment
    "story:major_entertainment_events": "Who wins awards season?",
    "story:oscars": "Where do the Oscars races stand?",
    "story:grammys": "Where do the Grammys races stand?",
    "story:emmys": "Where do the Emmys races stand?",
    "story:golden_globes": "Where do the Golden Globes races stand?",
    "story:met_gala": "Who shows up at the Met Gala?",
    "story:music_charts": "Who tops the charts?",
    "story:billboard_hot100": "Who tops the Billboard Hot 100?",
    "story:billboard_200": "Who tops the Billboard 200?",
    "story:spotify_charts": "Who tops the Spotify charts?",
    "story:drake_iceman": "How does the Drake record land?",
    # Sport
    "story:fifa_world_cup": "Who wins the World Cup?",
    "story:basketball_finals_path": "Who reaches the NBA Finals?",
    # #2602/#6444 split the numbered cards out into `story:ufc_event:331`, which
    # asks "What happens at UFC 331?". What stays behind under this key is, by
    # the minting rule's own words, everything that "names no single card" —
    # `\bufc\b.*\b(title|champion|main event)\b`. All 37 live members
    # (futures_markets, 2026-09-18) are season-long championship questions:
    # "Who will be UFC Heavyweight champion at the end of 2026?" and "Will Ciryl
    # Gane become UFC champion in 2026?". None is a fight, so "Who wins on the
    # next card?" — the sentence this family inherited before the split — was
    # false of every one of them, and a phone shot of Discover found three of
    # them folded under it. No year in the sentence: the year the members state
    # moves, and `_members_span_multiple_seasons` already refuses a family that
    # spans two of them.
    "story:ufc_events": "Who ends up with a UFC title?",
    "story:grand_slam_tennis": "Who wins the Slam?",
    "story:golf_truist_championship": "Who wins the Truist Championship?",
}


def resolve_story_question(
    story_key: str, member_names: list[str]
) -> tuple[str | None, str]:
    """``(question, source)`` for a story family, or ``(None, "none")``.

    ``source`` is ``authored`` / ``derived`` / ``none`` and rides the bundle's
    debug block, so a family folding on a derived phrase is visible in ops
    rather than having to be inferred from the copy.

    🔴 THE DERIVED PATH USES `_shared_member_phrase`, NOT `_derive_race_label`,
    AND THE DIFFERENCE IS THE WHOLE GUARD. `_derive_race_label` falls back to
    the SHORTEST MEMBER NAME when the members share no phrase — correct for the
    awards bundler, whose members are already known to be one race by
    `group_id`, and catastrophic here, where the fallback would manufacture a
    shared question out of one member's title. Two markets with nothing in
    common ("Oil above $90 in December?", "Taylor Swift engaged by New Year?")
    came back as "Who wins Oil above $90?" while this called the label helper —
    a group asserting a common question that does not exist. No shared phrase
    means no question means no bundle.
    """
    if is_congress_control_story_key(story_key):
        return US_CONGRESS_CONTROL_QUESTION, "authored"
    authored = AUTHORED_STORY_QUESTIONS.get(story_key)
    if authored:
        return authored, "authored"
    shared = _shared_member_phrase(member_names)
    if shared:
        return f"Who wins {shared}?", "derived"
    # A story_key is itself an assertion that these markets are one story
    # (`feed_market_quality._story_key` computed it from their names and
    # categories), so a family we simply have not written a sentence for still
    # has a question — a weaker one. This tier exists so clause (c) does not
    # quietly undo Queue 307's generalization, which made ANY story_key
    # foldable: every key on page one today is authored, so this is the tail,
    # and `_resolve_story_title` already logs each unknown key once so the tail
    # can be authored rather than guessed at.
    title, title_source = _resolve_story_title(story_key)
    # `neutral` rides with `fallback` deliberately (#6941): a key that names our
    # ranking is still unauthored, so it keeps this weaker tier — which is what
    # makes naming one of those keys a copy change and not a folding change.
    if title_source in ("fallback", "neutral") and title != "Related markets":
        return f"What's the latest on {title}?", "story_title"
    return None, "none"


_THEME_TITLES = {
    "ipo_valuation": "IPO valuation ranges",
    "commodity_ranges": "Commodity price ranges",
    "rotten_tomatoes_scores": "Rotten Tomatoes score ranges",
    "weather_distributions": "Weather ranges",
}

_THEME_REASONS = {
    "ipo_valuation": "Compare valuation range probabilities across IPO markets.",
    "commodity_ranges": "Compare price range probabilities across commodity markets.",
    "rotten_tomatoes_scores": "Compare score range probabilities across entertainment markets.",
    "weather_distributions": "Compare forecast range probabilities across weather markets.",
}


def _futures_data(item: dict[str, Any]) -> dict[str, Any]:
    if item.get("type") != "futures":
        return {}
    data = item.get("data")
    return data if isinstance(data, dict) else {}


def _discover_card(data: dict[str, Any]) -> dict[str, Any]:
    card = data.get("discover_card")
    return card if isinstance(card, dict) else {}


def _theme_for_item(item: dict[str, Any]) -> str | None:
    data = _futures_data(item)
    card = _discover_card(data)
    theme = card.get("comparison_theme")
    if theme not in PUBLIC_COMPARISON_BUNDLE_THEMES:
        return None
    if not card.get("bundle_candidate"):
        return None
    if card.get("suggested_format") != "threshold_heatmap":
        return None
    if card.get("public_source_disagreement"):
        return None
    points = card.get("threshold_points") or []
    if len(points) < 2:
        return None
    # #7403 — A COMPARISON BUNDLE COMPARES MAGNITUDES, AND TIME IS NOT ONE.
    #
    # Every theme in `PUBLIC_COMPARISON_BUNDLE_THEMES` asks "how much" — a
    # valuation, a price band, a score, a rainfall. A date ladder asks "by
    # when", and stacking the two in one bundle puts "when does Anthropic
    # announce an IPO?" beside "what is Anthropic worth at IPO?" under a single
    # shared question that is true of neither.
    #
    # This never fired before because the date parser only read MONTH-granularity
    # buckets, which no themed market happened to use: measured on the served
    # feed the day the day-granularity arm was written, all five cards passing
    # the four gates above were magnitude ladders and none was a date ladder.
    # Widening the parser put three date ladders in — "Anthropic IPO?",
    # "When will Anthropic officially announce an IPO?", and a Senate board that
    # `_COMMODITY_RE` reads as a commodity because the pollster is called Nate
    # SILVER. So the rule is written down rather than left to depend on which
    # labels a venue happens to write.
    #
    # `all`, matching `FuturesCard.ladderKind`'s `every`: the backend returns
    # date rungs whole and first, so a ladder is homogeneous by construction and
    # a mixture is not a date ladder either surface recognises.
    if all(point.get("source") == "date_bucket" for point in points):
        return None
    return str(theme)


def _market_entity_name(name: str, theme: str) -> str:
    compact = re.sub(r"\s+", " ", name or "").strip()
    compact = compact.rstrip("?")
    if theme == "ipo_valuation":
        compact = re.sub(r"\bClosing Market Cap\b", "", compact, flags=re.I)
        compact = re.sub(r"\bIPO\b.*$", "IPO", compact, flags=re.I)
    elif theme == "commodity_ranges":
        compact = re.sub(r"^Will\s+", "", compact, flags=re.I)
        compact = re.sub(r"\b(hit|be|close|settle|end)\b.*$", "", compact, flags=re.I)
    elif theme == "rotten_tomatoes_scores":
        compact = re.sub(r"\bRotten Tomatoes\b", "RT", compact, flags=re.I)
        compact = re.sub(r"\bscore\b", "", compact, flags=re.I)
    elif theme == "weather_distributions":
        compact = re.sub(r"\bon .*$", "", compact, flags=re.I)
    return compact.strip() or name


#: The three weather measures we can state a question about, and the shape that
#: identifies each one. Read off the market NAME for the two temperature
#: measures (the name is what says highest vs lowest) and off the OUTCOME LABELS
#: for the other two (the labels are what say "3+ consecutive days" or
#: "Category 4 or above").
_WEATHER_HIGH_RE = re.compile(r"\bhighest\s+temperature\b", re.I)
_WEATHER_LOW_RE = re.compile(r"\blowest\s+temperature\b", re.I)
_WEATHER_STREAK_RE = re.compile(r"\bconsecutive\s+days?\b", re.I)
_WEATHER_STORM_CATEGORY_RE = re.compile(r"\bcategory\s*\d", re.I)
#: The threshold a heat streak counts days above ("… above 90°F …"). Two cities
#: counting days over different temperatures are not one comparison.
_WEATHER_STREAK_THRESHOLD_RE = re.compile(r"\babove\s*(\d+)\s*°?\s*([cf])?\b", re.I)


def _threshold_labels(data: dict[str, Any]) -> list[str]:
    points = _discover_card(data).get("threshold_points") or []
    return [
        str(point.get("label") or "") for point in points if isinstance(point, dict)
    ]


def _temperature_unit(labels: list[str]) -> str:
    """The unit the OUTCOME LABELS state, never one inferred from them.

    "13°C or below" (Seoul) and "66° or below" (Washington DC) are three keys,
    not two: `°C`, `°F` and a bare degree sign. Reading the bare one as
    Fahrenheit would be right for every US city on the board today and wrong the
    first morning a venue lists an unqualified Celsius market — and the failure
    would be a heatmap silently comparing 13 against 66.
    """
    joined = " ".join(labels).lower()
    if "°c" in joined or "celsius" in joined:
        return "°C"
    if "°f" in joined or "fahrenheit" in joined:
        return "°F"
    if "°" in joined or "degree" in joined:
        return "deg"
    return "unitless"


def _measure_key(theme: str, data: dict[str, Any]) -> str | None:
    """What this market measures — the thing its bundle's question is about.

    #4785. `comparison_theme` is a CATEGORY, not a measure: `weather_distributions`
    is every weather market with two threshold points, and on production
    2026-09-10 that let one card ask "How warm does it get in these cities?" over
    a hurricane category, two counts of consecutive days above 90°F and one
    overnight low — true of none of its four members. The theme cannot narrow it,
    because the theme is exactly what those four have in common.

    So the bundle groups on this instead: what is measured, and in what unit.
    Returning None means we cannot state the measure, and a member we cannot
    state does not join a card that claims a shared question — it competes on its
    own, which is where it was before the bundler ran (#4147, option b).

    The other three public themes are single-measure by construction (an IPO's
    valuation, a commodity's price, a film's critic score), so they keep the
    theme as their key and their behaviour is unchanged.
    """
    if theme != "weather_distributions":
        if theme == "commodity_ranges" and is_non_price_commodity_market(data.get("name")):
            return None
        return theme

    name = str(data.get("name") or "")
    labels = _threshold_labels(data)
    if _WEATHER_HIGH_RE.search(name):
        return f"weather:temp_high:{_temperature_unit(labels)}"
    if _WEATHER_LOW_RE.search(name):
        return f"weather:temp_low:{_temperature_unit(labels)}"
    if any(_WEATHER_STREAK_RE.search(label) for label in labels):
        match = _WEATHER_STREAK_THRESHOLD_RE.search(name)
        threshold = (
            f"{match.group(1)}{(match.group(2) or '').upper()}" if match else "unstated"
        )
        return f"weather:heat_streak_days:{threshold}"
    if sum(bool(_WEATHER_STORM_CATEGORY_RE.search(label)) for label in labels) >= 2:
        return "weather:storm_category"
    return None


def _item_id(item: dict[str, Any]) -> str:
    data = item.get("data") if isinstance(item.get("data"), dict) else {}
    return f"{item.get('type')}:{data.get('id')}"


def _bundle_id(theme: str, items: list[dict[str, Any]]) -> str:
    ids = "-".join(str((_futures_data(item)).get("id")) for item in items)
    return f"comparison:{theme}:{ids}"


def _bundle_subtitle(measure: str, count: int) -> str:
    """The comparison bundle's shared question (D1 clause c, #4066).

    These four themes already knew what their members had in common — the old
    strings said it as a count and a basis ("4 IPO markets compared by valuation
    range"). Said as the question the members are answers to, the same fact
    tells a reader what they will learn by opening it. The count is not lost: it
    is the member list the card renders directly underneath.

    #4785 — KEYED ON THE MEASURE, NOT THE THEME. A theme's question is only the
    members' question when the theme has one measure in it. Three of the four do;
    `weather_distributions` holds temperatures, durations and storm categories,
    and its one authored sentence was false of all four members it shipped over.
    Each weather measure now answers for itself, and the grouping in
    :func:`_measure_key` is what makes each sentence true of every member under it.
    """
    if measure == "ipo_valuation":
        return "Which of these companies lists at the highest valuation?"
    if measure == "commodity_ranges":
        return "Where do these commodity prices land?"
    if measure == "rotten_tomatoes_scores":
        return "Which of these lands best with the critics?"
    if measure.startswith("weather:temp_high:"):
        return "How hot does it get in these cities?"
    if measure.startswith("weather:temp_low:"):
        return "How cold does it get in these cities?"
    if measure.startswith("weather:heat_streak_days:"):
        return "How long does the hot stretch run in these cities?"
    if measure == "weather:storm_category":
        return "How strong do these storms get?"
    return f"What do these {count} markets say together?"


def _member_outcomes_are_dates(data: Mapping[str, Any]) -> bool:
    """Return True when a bundle member's outcomes form a multi-date ladder."""
    dc = data.get("discover_card")
    if isinstance(dc, Mapping):
        raw_pts = dc.get("threshold_points") or ()
        priced = [
            pt
            for pt in raw_pts
            if isinstance(pt, Mapping) and pt.get("probability") is not None
        ]
        if len(priced) >= 2 and all(
            str(pt.get("source") or "") == "date_bucket" for pt in priced
        ):
            return True
    top_outs = data.get("top_outcomes") or ()
    if isinstance(top_outs, Sequence) and not isinstance(top_outs, (str, bytes)):
        return _outcomes_are_all_date_buckets(
            [dict(o) for o in top_outs if isinstance(o, Mapping)]
        )
    return False


def _bundle_member_single_row_label(data: Mapping[str, Any]) -> Optional[str]:
    """Return the single level or deadline a collapsed bundle row displays."""
    dc = data.get("discover_card")
    if isinstance(dc, Mapping) and dc.get("suggested_format") == "threshold_heatmap":
        raw_pts = dc.get("threshold_points") or ()
        priced = [
            pt
            for pt in raw_pts
            if isinstance(pt, Mapping) and pt.get("probability") is not None
        ]
        if len(priced) >= 2:
            priced.sort(key=lambda pt: float(pt.get("value") or 0.0))
            above50 = [pt for pt in priced if float(pt.get("probability") or 0.0) >= 0.5]
            if above50:
                is_date = all(str(pt.get("source") or "") == "date_bucket" for pt in priced)
                chosen_pt = above50[0] if is_date else above50[-1]
                lbl = str(chosen_pt.get("label") or "").strip()
                if lbl:
                    return lbl
    top_outs = data.get("top_outcomes") or ()
    if top_outs and isinstance(top_outs[0], Mapping):
        lbl = str(top_outs[0].get("name") or "").strip()
        if lbl:
            return lbl
    return None


def _public_member_item(item: dict[str, Any]) -> dict[str, Any]:
    raw_name = item.get("_raw_market_name")
    pub = {
        key: value
        for key, value in item.items()
        if not key.startswith("_")
        and key
        not in {
            "personalization_trace",
            "_review_decision",
            "_review_decision_scope",
            "_review_decision_scope_key",
            "_review_decision_penalty",
        }
    }
    data = pub.get("data")
    if isinstance(data, Mapping):
        template_source = (
            raw_name
            if isinstance(raw_name, str) and _ANY_TEMPLATE_BLANK.search(raw_name)
            else data.get("name")
        )
        if isinstance(template_source, str) and _ANY_TEMPLATE_BLANK.search(template_source):
            if _member_outcomes_are_dates(data):
                filled = fill_market_display_name_blank(
                    template_source,
                    single_row=False,
                )
                updated_data = {
                    k: v
                    for k, v in data.items()
                    if k != "title_states_single_answer"
                }
                if filled:
                    updated_data["name"] = filled
                pub["data"] = updated_data
            else:
                chosen_label = _bundle_member_single_row_label(data)
                if chosen_label:
                    filled = fill_market_display_name_blank(
                        template_source,
                        chosen_label,
                        single_row=True,
                    )
                    if filled:
                        pub["data"] = {
                            **data,
                            "name": filled,
                            "title_states_single_answer": True,
                        }
    return pub


_BINARY_POLARITY_NAMES: frozenset[str] = frozenset(
    {"yes", "no", "true", "false", "over", "under", "draw", "tie", "other", "none"}
)
_BINARY_QUESTION_LEAD_RE = re.compile(
    r"^(will|does|do|is|are|can|could|did|would|should|has|have)\s+",
    re.I,
)
_SUBJECT_STOP_WORDS: frozenset[str] = frozenset(
    {
        "will", "does", "do", "is", "are", "be", "the", "a", "an", "in", "of",
        "on", "at", "for", "to", "by", "or", "and", "who", "what", "which",
        "win", "wins", "winner", "named", "become", "becomes",
    }
)


def _canonical_member_id(item: dict[str, Any]) -> str:
    data = _futures_data(item) or (
        item.get("data") if isinstance(item.get("data"), dict) else {}
    )
    mid = data.get("id") if data.get("id") is not None else data.get("market_id")
    if mid is not None:
        return f"{item.get('type') or 'futures'}:{mid}"
    return f"obj:{id(item)}"


def _subject_tokens(name: str) -> set[str]:
    return {
        tok
        for tok in _name_tokens(name)
        if tok not in _SUBJECT_STOP_WORDS and len(tok) >= 2
    }


def _field_leader_spec(item: dict[str, Any]) -> tuple[str, list[str], str, set[str]] | None:
    """Return ``(member_key, leader_tokens, group_id, subject_tokens)`` if ``item`` is
    a multi-outcome field with a named leading contender; else None (#13805).
    """
    data = _futures_data(item)
    if not data:
        return None
    outcomes = [o for o in (data.get("top_outcomes") or []) if isinstance(o, dict)]
    outcome_names = [str(o.get("name") or "").strip() for o in outcomes]
    outcome_names = [n for n in outcome_names if n]
    if not outcome_names:
        return None
    lower_set = {n.casefold() for n in outcome_names}
    outcome_count = int(data.get("outcome_count") or len(outcome_names))
    if outcome_count < 2:
        return None
    if outcome_count == 2 and lower_set.issubset(_BINARY_POLARITY_NAMES):
        return None
    leader_raw = outcome_names[0]
    if leader_raw.casefold() in _BINARY_POLARITY_NAMES:
        return None
    leader_toks = _name_tokens(leader_raw)
    if not leader_toks:
        return None
    return (
        _canonical_member_id(item),
        leader_toks,
        str(data.get("group_id") or "").strip(),
        _subject_tokens(str(data.get("name") or "")),
    )


def _is_binary_yes_no_member(item: dict[str, Any]) -> bool:
    """True when a bundle member is a single yes-or-no binary question (#13805)."""
    data = _futures_data(item)
    if not data:
        return False
    outcomes = [o for o in (data.get("top_outcomes") or []) if isinstance(o, dict)]
    outcome_names = [
        str(o.get("name") or "").strip().casefold()
        for o in outcomes
        if str(o.get("name") or "").strip()
    ]
    raw_count = data.get("outcome_count")
    if raw_count is not None and int(raw_count) > 2:
        return False
    if len(outcome_names) >= 3:
        return False
    if outcome_names and set(outcome_names).issubset({"yes", "no"}):
        return True
    discover_card = _discover_card(data)
    if str(discover_card.get("suggested_format") or "") == "binary_probability":
        return True
    name = str(data.get("name") or "").strip()
    return bool(name and (_BINARY_QUESTION_LEAD_RE.match(name) or name.endswith("?")))


def _sanitize_bundle_members(members: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Enforce grouped-card member invariants across all bundlers (#13805):

    1. A grouped card never repeats the same market (deduped by canonical market id).
    2. A grouped card never shows a multi-outcome field's leader and that leader's
       own yes-or-no binary market as two separate rows.
    """
    deduped: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in members:
        if not isinstance(item, dict):
            continue
        cid = _canonical_member_id(item)
        if cid in seen_ids:
            continue
        seen_ids.add(cid)
        deduped.append(item)

    field_leaders = [
        spec
        for item in deduped
        if (spec := _field_leader_spec(item)) is not None
    ]
    if not field_leaders:
        return deduped

    filtered: list[dict[str, Any]] = []
    for item in deduped:
        if not _is_binary_yes_no_member(item):
            filtered.append(item)
            continue
        cid = _canonical_member_id(item)
        data = _futures_data(item)
        b_name = str(data.get("name") or "")
        b_tokens = _name_tokens(b_name)
        b_subject = _subject_tokens(b_name)
        b_group = str(data.get("group_id") or "").strip()

        redundant = False
        for f_cid, leader_toks, f_group, f_subject in field_leaders:
            if f_cid == cid:
                continue
            if not _contains_subseq(b_tokens, leader_toks):
                continue
            same_group = bool(b_group and f_group and b_group == f_group)
            leader_set = set(leader_toks)
            f_subject_core = {
                tok for tok in (f_subject - leader_set)
                if not tok.isdigit()
            }
            b_subject_core = {
                tok for tok in (b_subject - leader_set)
                if not tok.isdigit()
            }
            f_years = {tok for tok in f_subject if len(tok) == 4 and tok.isdigit()}
            b_years = {tok for tok in b_subject if len(tok) == 4 and tok.isdigit()}
            years_compatible = not f_years or not b_years or f_years == b_years
            exact_subject_match = (
                years_compatible
                and len(f_subject_core) >= 2
                and f_subject_core == b_subject_core
            )
            if same_group or exact_subject_match:
                redundant = True
                break
        if not redundant:
            filtered.append(item)
    return filtered


def _apply_call_217_narrowed_bundle_copy(
    bundle: dict[str, Any],
    hit: TraitHit | None,
) -> dict[str, Any]:
    """Ensure narrowed 3–5 row bundle copy truthfully names the shared trait."""
    if hit is None:
        return bundle
    shared = hit.display_name
    data = bundle.get("data")
    current_title = str(
        (data.get("title") if isinstance(data, dict) else None)
        or bundle.get("headline")
        or ""
    ).strip()
    if shared.lower() not in current_title.lower():
        new_title = f"{shared}: {current_title}" if current_title else shared
        bundle["headline"] = new_title
        if isinstance(data, dict):
            data["title"] = new_title
    if isinstance(data, dict) and data.get("story_key") == "swings":
        sq = f"What moved for {shared} today?"
        bundle["reason"] = sq
        data["shared_question"] = sq
    return bundle


def _make_bundle_item(
    theme: str, measure: str, items: list[dict[str, Any]]
) -> dict[str, Any]:
    items = _sanitize_bundle_members(items)
    score = max(float(item.get("score") or 0) for item in items)
    sort_time = max(float(item.get("_sort_time") or 0) for item in items)
    title = _THEME_TITLES.get(theme, "Comparable market ranges")
    member_ids = [(_futures_data(item)).get("id") for item in items]
    public_items = [_public_member_item(item) for item in items]
    entities = [
        _market_entity_name(str((_futures_data(item)).get("name") or ""), theme)
        for item in public_items
    ]
    subtitle = _bundle_subtitle(measure, len(items))
    return {
        "type": "bundle",
        "score": score,
        "reason": subtitle,
        "headline": title,
        "context_summary": _THEME_REASONS.get(theme),
        "data": {
            "id": _bundle_id(theme, items),
            "title": title,
            "kind": "comparison",
            "shared_question": subtitle,
            "comparison_theme": theme,
            "item_count": len(items),
            "member_ids": member_ids,
            "items": public_items,
            "entities": entities,
            "debug_bundles": {
                "grouped_by": "discover_card.comparison_theme+measure",
                "theme": theme,
                "measure": measure,
                "member_ids": member_ids,
                "member_names": [(_futures_data(item)).get("name") for item in public_items],
                "public_source_disagreement": False,
            },
        },
        "_sort_time": sort_time,
    }


def assemble_discover_comparison_bundles(
    items: list[dict[str, Any]],
    *,
    min_items: int = 2,
    max_items_per_bundle: int = 4,
    max_bundles_per_theme: int = 1,
) -> list[dict[str, Any]]:
    """Replace safe related futures with explicit comparison bundle feed items.

    Bundles are intentionally narrow: they require deterministic card metadata,
    at least two threshold points per represented market, and a public allowlisted
    comparison theme. Source disagreement remains QA-only and is never a public
    grouping theme.

    #4785 — CANDIDATES ARE GROUPED BY (THEME, MEASURE), NOT BY THEME. A theme is a
    category; the card's one sentence is about a measure, and where the two came
    apart the sentence was false of every member (see :func:`_measure_key`). A
    market whose measure cannot be stated is not a candidate at all. Still at most
    one bundle per theme, so a theme holding several measures serves its
    best-scoring one and the rest compete as individual cards.
    """

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    seen_entities: dict[tuple[str, str], set[str]] = {}
    for item in items:
        theme = _theme_for_item(item)
        if theme is None:
            continue
        measure = _measure_key(theme, _futures_data(item))
        if measure is None:
            continue
        name = str(_futures_data(item).get("name") or "")
        entity = _market_entity_name(name, theme).lower()
        if not entity:
            continue
        key = (theme, measure)
        seen_entities.setdefault(key, set())
        if entity in seen_entities[key]:
            continue
        seen_entities[key].add(entity)
        groups.setdefault(key, []).append(item)

    # One bundle per theme, chosen by the same yardstick the bundle competes on:
    # its score (its best member), then its member count. Ties keep the group
    # whose first member ranks earliest, because `groups` is in feed order.
    best_by_theme: dict[str, tuple[tuple[float, int], list[dict[str, Any]], str]] = {}
    for (theme, measure), candidates in groups.items():
        sanitized = _sanitize_bundle_members(candidates)
        initial = sanitized[:max_items_per_bundle]
        if len(initial) < min_items:
            continue
        repaired, narrowed_hit = repair_lopsided_group(
            initial,
            fallback_pool=sanitized[max_items_per_bundle:],
            traits=ALL_CALL_217_TRAITS,
            min_members=max(2, min_items),
            target_count=min(len(sanitized), max_items_per_bundle),
            id_fn=_item_id,
        )
        if repaired is None:
            continue
        top_candidates = repaired
        if len(top_candidates) < min_items:
            continue
        rank = (
            max(float(item.get("score") or 0) for item in top_candidates),
            len(top_candidates),
        )
        incumbent = best_by_theme.get(theme)
        if incumbent is None or rank > incumbent[0]:
            best_by_theme[theme] = (rank, top_candidates, measure, narrowed_hit)

    bundle_items_by_theme: dict[str, list[dict[str, Any]]] = {}
    represented_ids: set[str] = set()
    for theme, (_rank, top_candidates, measure, narrowed_hit) in best_by_theme.items():
        bundles = [
            _apply_call_217_narrowed_bundle_copy(
                _make_bundle_item(theme, measure, top_candidates), narrowed_hit
            )
        ]
        bundle_items_by_theme[theme] = bundles[:max_bundles_per_theme]
        if not bundle_items_by_theme[theme]:
            continue
        represented_ids.update(_item_id(item) for item in top_candidates)

    if not represented_ids:
        return items

    emitted_themes: set[str] = set()
    output: list[dict[str, Any]] = []
    for item in items:
        item_id = _item_id(item)
        if item_id not in represented_ids:
            output.append(item)
            continue
        theme = _theme_for_item(item)
        if theme is None or theme in emitted_themes:
            continue
        emitted_themes.add(theme)
        output.extend(bundle_items_by_theme.get(theme, []))

    return output


# ── Theme bundles (geopolitics archetype — Phase 1, slice 1) ──────────────────


def _theme_story_key(item: dict[str, Any]) -> str | None:
    """Story key for a feed item, or None if it is not foldable into a theme.

    Prefers the ``_quality_story_key`` the scoring pass already attached, because
    that is the key the upstream diversity caps grouped on AND the one that
    honours a ``persisted_story_key`` override (``classify_market_quality`` ->
    ``enrich_markets``). Falling out of step with the caps would let the bundler
    group on a different key than the one that decided how many members survived.

    Falls back to recomputing from the public name/category when the field is
    absent or not a real key — the serving path pops ``_quality_story_key``
    later, so this keeps the bundler decoupled from field lifecycle (and makes
    the function safe to call on already-cleaned items).
    """
    data = _futures_data(item)
    if not data:
        return None
    congress_key = congress_control_story_key_for_item(item)
    if congress_key is not None:
        return congress_key
    carried = item.get("_quality_story_key")
    if isinstance(carried, str) and carried.startswith("story:"):
        if not has_congress_control_story_prefix(carried):
            if carried == "story:oil" and is_non_price_commodity_market(data.get("name")):
                return None
            return carried
    name = str(data.get("name") or "")
    if not name:
        return None
    category = data.get("llm_sport_category") or data.get("sport") or ""
    computed = compute_story_key(name, str(category))
    if computed == "story:oil" and is_non_price_commodity_market(name):
        return None
    return computed


def _theme_withhold_reason_for(
    quality_class: str | None, public_source_disagreement: bool
) -> str | None:
    """The ONE theme-membership predicate (#9925 / #9935); None means admit.

    Both callers decide through this: :func:`_theme_member_eligible` on the
    feed path (which reads the ``_quality_class`` the feed already attached, so
    nothing is classified twice) and :func:`theme_member_withhold_reason` for a
    caller that holds only the market's public fields.
    """
    if quality_class == "suppress":
        return "suppressed"
    if quality_class == "low_quality":
        return "low_quality"
    if public_source_disagreement:
        return "public_source_disagreement"
    return None


def theme_member_withhold_reason(
    *,
    market_name: str | None,
    sport_category: str | None = None,
    outcome_names: list[str] | None = None,
    external_id: str | None = None,
    status: str | None = None,
    public_source_disagreement: bool = False,
) -> str | None:
    """Why a market may not sit in a theme collection, or None if it may.

    Public so a collection page builds its membership from the same rule the
    feed folds by — import it, never copy it. Takes the classifier's own
    arguments (feed.py's ``classify_market_quality`` call) and returns
    ``"suppressed"``, ``"low_quality"``, ``"public_source_disagreement"`` or
    None.
    """
    quality = classify_market_quality(
        market_name=market_name,
        sport_category=sport_category,
        outcome_names=outcome_names,
        external_id=external_id,
        status=status,
    )
    return _theme_withhold_reason_for(
        quality.quality_class, bool(public_source_disagreement)
    )


def _theme_member_eligible(item: dict[str, Any]) -> bool:
    """Whether a candidate may be folded into a theme bundle.

    Theme bundles carry no threshold points (unlike comparison bundles), so the
    gates that apply are the two that decide whether a card is publishable at
    all: source disagreement is a data bug we never surface as a feature ("the
    blend is the product"), and a low-quality family is suppressed rather than
    promoted into a bundle. Decided by :func:`_theme_withhold_reason_for`, the
    same predicate :func:`theme_member_withhold_reason` exposes. A ``suppress``
    item never reaches the bundler (feed.py drops it first), so the extra arm
    changes nothing here.
    """
    card = _discover_card(_futures_data(item))
    return (
        _theme_withhold_reason_for(
            item.get("_quality_class"), bool(card.get("public_source_disagreement"))
        )
        is None
    )


# Back-compat alias for slice-1 callers/tests.
_geopolitics_story_key = _theme_story_key


def _theme_bundle_id(story_key: str, items: list[dict[str, Any]]) -> str:
    ids = "-".join(str(_futures_data(item).get("id")) for item in items)
    return f"theme:{story_key}:{ids}"


# ── A SHARED QUESTION IS A CLAIM ABOUT THE MEMBERS (#4147) ───────────────────
#
# `resolve_story_question` reads AUTHORED_STORY_QUESTIONS by `story_key` alone
# and never looks at who is in the group, so an authored sentence bypasses the
# guard the derived path already carries ("No shared phrase means no question
# means no bundle"). Served on production 2026-09-10 20:36Z:
#
#     Who wins the World Cup?
#       · 2027 FIFA Women's World Cup Champion   soccer:FIFA_WC:championship:2027
#       · 2030 FIFA World Cup Champion           soccer:FIFA_WC:championship:2030
#
# Two tournaments three years apart under one question in the singular. A reader
# who restates the header — the D1 bar — is handed Spain at 20% and France at
# 12% and cannot tell which one answers it. Neither does.
#
# THE AXIS IS SEASON, NOT COHORT, AND THAT IS A MEASUREMENT RATHER THAN A TASTE.
# The obvious key ("men's and women's are different cohorts") was checked against
# all nine theme bundles served at that timestamp and is WRONG: it would also
# split `story:grand_slam_tennis`, whose members are the US Open men's and
# women's singles — `tennis::championship:2026` for both, the same tournament in
# the same season, and a group a reader wants kept. Season splits the World Cup
# and touches nothing else: 1 of the 9 changes, and it is the defect.
#
# AN UNKNOWN SEASON NEVER SPLITS. Four of those nine (ai, macro_rates,
# middle_east_conflict, russia_ukraine) carry members with no canonical key at
# all, so reading "unknown" as disagreement would dissolve four honest bundles on
# missing data — the fix would cost more than the bug. Only two members that both
# STATE a season, and state different ones, are evidence the question is false.
#
# Season comes from the canonical key and not from `resolution_date`: the 2030
# World Cup resolves 2031-01-15, so the date's year is not the season.

#: `futures_categorization.compute_canonical_market_key` builds exactly
#: ``{sport}:{league}:{category}:{season}`` — always four parts, any of which may
#: be empty. Read positionally, so a malformed key degrades to "season unknown"
#: rather than raising inside the feed (gotcha #42).
_CANONICAL_KEY_PARTS = 4
_CANONICAL_KEY_SEASON_INDEX = 3


def _member_season(item: dict[str, Any]) -> str | None:
    """The season a member states, or ``None`` when it does not state one."""
    key = _futures_data(item).get("canonical_market_key")
    if not isinstance(key, str):
        return None
    parts = key.split(":")
    if len(parts) != _CANONICAL_KEY_PARTS:
        return None
    return parts[_CANONICAL_KEY_SEASON_INDEX].strip() or None


def _members_span_multiple_seasons(items: list[dict[str, Any]]) -> bool:
    """Whether two members state seasons that disagree.

    False when every member is silent about its season, and false when only one
    of them speaks — see the block above for why silence is not disagreement.
    """
    seasons = {season for season in map(_member_season, items) if season}
    return len(seasons) > 1


# ── CANDIDACY IS NOT VICTORY (#7552) ─────────────────────────────────────────
#
# #4147 above made an authored sentence answerable to its members along ONE
# axis (season). This is the second axis, and it is the one the golf comment
# below already states in prose: "Who wins the BMW PGA Championship?" is false
# of the hole-in-one row sitting right under it. A shared question is a claim
# about the members, and a member that answers a DIFFERENT question does not
# stop being wrong because it shares a topic.
#
# Served on production 2026-09-20 16:47Z, Discover page one, slot 5, headed
# "Who wins in 2028?":
#
#     Who will announce Presidential run before 2028?   90%
#       J.D. Vance leads at 90%
#
# Announcing a run is not winning one, and the 90% reads as a 90% chance of
# WINNING to a reader who takes the heading at its word. `_story_key` assigns
# `story:us_2028_election` from a topic regex alone — a year plus any of four
# election nouns — so membership carries topic + timeframe and neither question
# family nor cohort. Measured over all 42,325 open markets (2026-09-20 16:5xZ):
# 115 markets take that key and the authored sentence is false of 85, because
# the "Will X announce a Presidential run before 2028?" family is one Kalshi
# series decomposed per person — 75 rows that will keep winning seats in a
# bundle capped at a handful.
#
# THIS IS A CLASS, NOT AN INSTANCE. #6890 ("Who wins on the next card?" over
# three UFC futures), #4147, #6353 ("Who wins Be evicted?"), #4785 — all closed,
# all the same shape, all fixed one story at a time, none leaving a guard. So
# the claim is read off the authored sentence rather than listed per key: any
# future "Who wins …?" inherits this automatically, which is the only way the
# fifth instance does not need a fifth patch.
#
# TWO DELIBERATE LIMITS, BOTH FAIL-OPEN (#4147's "an unknown season never
# splits"):
#
#   1. Only a VICTORY question is guarded. Measured over the same population,
#      the candidacy vocabulary also matches 3 members of
#      `story:middle_east_conflict` ("Will Iran withdraw from the NPT before
#      2027?") — and those are honest members, because that family asks "Where
#      is the Middle East conflict heading?", which a withdrawal genuinely
#      answers. The verb is only disqualifying once the sentence above it
#      promises a winner.
#   2. Only an AUTHORED question is guarded. The derived tier phrases itself
#      "Who wins {shared}?" and would classify as victory, but its members were
#      selected BY their shared phrase, and the golf/UFC prefixes override the
#      sentence to "What happens at X?" after this runs. Guarding only what
#      `AUTHORED_STORY_QUESTIONS` states keeps the claim and the check reading
#      the same string.
#
# Effect over the whole population: 85 evictions from 6,079 members under
# authored keys (1.4%) — 83 of the 2028 key, 2 of `story:regional_us_elections`
# ("Will Bernie endorse Kshama Sawant…", "Will Lauren Boebert drop out of the
# CO-04 race?"), both true. Zero members move under `story:ufc_events`,
# `story:fifa_world_cup`, `story:grand_slam_tennis`,
# `story:major_entertainment_events` or `story:music_charts` — the winner
# families whose "Will X become champion…" phrasing is the obvious false
# positive, and is not one: becoming the champion IS winning.
#
# An evicted member is NOT dropped from the feed. It never enters the cluster,
# so it is absent from `represented_ids` and falls through the emit loop as its
# own card — exactly where it was before the bundler ran (D1 clause c). An
# evicted OVERFLOW member simply frees a seat, since the reserve can never be
# emitted standalone.
_VICTORY_QUESTION_RE = re.compile(
    r"\b(who|which)\b.{0,40}\b"
    r"(wins?|winner|tops?|beats?|reaches?|ends\s+up\s+with|comes\s+out\s+on\s+top)\b",
    re.IGNORECASE,
)

#: Acts that are ABOUT a contest without being the winning of it — entering it,
#: leaving it, or backing someone else in it. Read as a deny-list rather than a
#: positive "is a winner market" test on purpose: the winner markets in these
#: families are phrased a dozen ways ("2028 Republican presidential nominee",
#: "Which party wins…", "Will a Trump family member be the … nominee?") and a
#: positive test would evict the ones it failed to recognise, which is the
#: expensive direction of the error.
_CANDIDACY_NOT_VICTORY_RE = re.compile(
    r"""
      \b(announce|announces|announcing|declare|declares|declaring)\b
        .{0,40}\b(run|runs|running|candidacy|bid|campaign)\b
    | \b(run|runs|running)\s+for\b
    | \b(enter|enters|entering|join|joins)\b.{0,20}\b(race|contest|primary|field)\b
    | \b(withdraw|withdraws|drop\s+out|drops\s+out|suspend|suspends)\b
    | \b(concede|concedes|endorse|endorses|endorsement)\b
    | \b(be|become|becomes)\s+a\s+candidate\b
    | \b(file|files|filing)\b.{0,20}\bto\s+run\b
    | \b(seek|seeks|seeking)\b.{0,20}\bnomination\b
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _story_question_promises_a_winner(story_key: str) -> bool:
    """Whether this family's AUTHORED sentence promises the reader a winner."""
    authored = (
        US_CONGRESS_CONTROL_QUESTION
        if is_congress_control_story_key(story_key)
        else AUTHORED_STORY_QUESTIONS.get(story_key)
    )
    return bool(authored and _VICTORY_QUESTION_RE.search(authored))


def _member_answers_story_question(story_key: str, item: dict[str, Any]) -> bool:
    """Whether a member may sit under its family's authored question.

    ``True`` for every member of a family we make no checkable promise about —
    the guard is a narrowing of one specific claim, not a general relevance
    test, and an unrecognised name is kept.
    """
    if not _story_question_promises_a_winner(story_key):
        return True
    name = str(_futures_data(item).get("name") or "")
    return not _CANDIDACY_NOT_VICTORY_RE.search(name)


# ── AN AWARDS QUESTION IS ASKED OF AWARDS MARKETS (#9925 / #9935) ────────────
#
# `story:major_entertainment_events` is minted from the name alone
# (`\boscars?\b` and friends), so a boxer or a tennis player called Oscar lands
# under "Who wins awards season?" beside Best Picture — "Will Oscar Collazo win
# his next fight?" (61082201) and an M15 Baku "Oscar Brown" match
# (63448382/63448383). The family is entertainment by definition, and the
# category vocabulary folds film, TV, music and awards into `entertainment`, so
# a member outside it is a name collision, not a nominee. Like #7552's refusal,
# the gate sits at both admission sites with each site's existing semantics: a
# refused MAIN item is not dropped — it falls through to its own card — while a
# refused overflow-reserve row only loses the bundle seat (the reserve is not in
# ``items`` and was never emittable standalone; see `_with_story_overflow`).
_STORY_KEYS_REQUIRING_ENTERTAINMENT = frozenset(
    {
        "story:major_entertainment_events",
        "story:oscars",
        "story:grammys",
        "story:emmys",
        "story:golden_globes",
        "story:met_gala",
    }
)


def _member_fits_story(story_key: str, item: dict[str, Any]) -> bool:
    """Whether a member belongs to its family's subject at all.

    ``True`` for every family that makes no category claim.
    """
    if story_key in _STORY_KEYS_REQUIRING_ENTERTAINMENT:
        return _is_entertainment(item)
    return True


# ── A DERIVED KEY CANNOT BE AUTHORED, SO ITS COPY IS CUT FROM THE MEMBERS ────
#
# #6423 mints one story key PER GOLF TOURNAMENT, which means the key did not
# exist when this file was written and can never appear in AUTHORED_STORY_TITLES
# or AUTHORED_STORY_QUESTIONS. Both fallbacks below it are wrong here:
#
#   `_derive_story_title` un-slugifies the key   -> "Golf Tournament:bmw PGA Championship"
#   `_shared_member_phrase` lower-cases and stri -> "nationwide children s hospital championship"
#
# and either would be the bundle's HEADLINE on a reader's screen (notice 34).
# So the tournament is cut verbatim out of a member's own name by the same
# grammar that minted the key, and the question is authored once for the
# prefix.
#
# 🔴 THE QUESTION IS "WHAT HAPPENS AT", NOT "WHO WINS", AND THAT IS #4147's
# RULE APPLIED BEFORE IT COULD BITE. A shared question is a claim about the
# members, and these members are not all about winning: the family is winner,
# the cut, top-5/10/20, each round's leader, a hole-in-one, a playoff and an
# albatross. "Who wins the BMW PGA Championship?" — the phrasing the neighbouring
# authored golf key uses — is false of the hole-in-one row sitting right under
# it. "What happens at the BMW PGA Championship?" is true of every member, which
# is the bar clause (c) actually sets.
def _golf_tournament_bundle_copy(
    story_key: str, member_names: list[str]
) -> tuple[str, str] | None:
    """``(label, question)`` for a derived golf-tournament family, or None."""
    names = [
        tournament
        for tournament in (golf_tournament_display_name(n) for n in member_names)
        if tournament
    ]
    if not names:
        # Fail closed: no member states a tournament we can name, so there is
        # no honest headline and the members compete on their own.
        return None
    # Members of one key slugify identically, so this only ever picks between
    # spellings of the same tournament; the most common wins, ties by first
    # appearance (i.e. by the best-scoring member).
    #
    # THE VOTE NEEDS A QUALITY GATE BEFORE IT COUNTS, because the venue disagrees
    # with ITSELF (#7348). Kalshi ships this one tournament both ways —
    # `BMW PGA Championship End of Round 3 Leader` and
    # `Bmw Pga Championship: Top 10 Finishers` — so "most common" is a vote over
    # strings of unequal quality, and on a SUBSET it loses. Production `?q=pga`
    # served a four-member family, three garbled to one correct, and headed
    # itself `Bmw Pga Championship`: Alex's bug report 145 ("awkward to see 'Mma'
    # with the 2nd and 3rd letter in lowercase", #1938) on a tournament a reader
    # searched for by its acronym, while the family's own members spelled it
    # right. The corpus-wide majority is the correct spelling 5-to-3; the family
    # the reader got was the unlucky slice.
    #
    # `t != t.title()` is the whole test, and it is EVIDENCE rather than a rule
    # about acronyms: `str.title()` is exactly the transform that damages
    # `BMW` -> `Bmw`, so a string it would CHANGE carries interior capitals no
    # title-caser could have produced. `BMW PGA Championship` is kept because
    # `.title()` would alter it; `Bmw Pga Championship` is indistinguishable from
    # that function's own output and cannot be evidence of anything. Nothing is
    # invented — every candidate is still a string the venue actually wrote, and
    # the verbatim rule `golf_tournament_display_name` exists to protect is
    # untouched.
    #
    # FAILS OPEN, which is why it is safe on the rest of the corpus. A tournament
    # whose real name IS plain title case — `Biltmore Championship Asheville`,
    # `The Open`, every ordinary stop — yields an empty preferred set, the pool
    # falls back to every candidate, and the label is byte-identical to what
    # shipped before. The gate can only ever act on a family that holds two
    # spellings of one name, one of which is provably damaged.
    #
    # 🪤 IT RANKS CASING EVIDENCE, NOT BEAUTY. Were a venue to ship
    # `BMW PGA CHAMPIONSHIP`, that also survives `.title()` and would compete on
    # count like any other candidate — this does not prefer the prettiest string,
    # only a string that cannot be title-caser output. No such all-caps sibling is
    # in the corpus today; if one appears it is a new finding, not this rule
    # misfiring.
    #
    # One helper, both surfaces: `story_family_label` routes `/api/events/search`
    # here too, so the search family header and the Discover bundle headline move
    # together and cannot drift apart again.
    preferred = [t for t in names if t != t.title()]
    pool = preferred or names
    label = max(pool, key=lambda t: (pool.count(t), -pool.index(t)))
    article = "" if _LABEL_LEAD_RE.match(label) else "the "
    return label, f"What happens at {article}{label}?"


def story_family_label(story_key: str, member_names: list[str]) -> str | None:
    """The reader-facing name for a story family, or ``None`` when none is honest.

    ONE STORY VOCABULARY FOR EVERY SURFACE THAT HEADS A GROUP WITH IT (#6941).
    The bundler below resolves a story key's display name three ways — the
    authored map, the per-tournament golf copy, the per-event UFC name — and
    `/api/events/search` resolved it a FOURTH way, by string surgery on the key
    itself (`key.split(":", 1)[1].replace("_", " ").title()`). That fourth way
    put the machine key on a reader's screen, colon included: searching
    "UFC 331" headed its group `Ufc Event:331`, and "BMW PGA Championship" gave
    `Golf Tournament:Bmw Pga Championship` — the very string the comment above
    `_golf_tournament_bundle_copy` predicted, arriving on the other surface.

    Neither prefix arm can be re-derived by a caller: a key minted per event or
    per tournament "can never appear in AUTHORED_STORY_TITLES", so a second
    implementation is a second thing to forget. Hence one function, called by
    both. `None` means here exactly what it means to the bundler — no honest
    headline exists, so the members are better off competing on their own.
    """
    if story_key.startswith(GOLF_TOURNAMENT_STORY_PREFIX):
        resolved = _golf_tournament_bundle_copy(story_key, list(member_names))
        return resolved[0] if resolved else None
    if story_key.startswith(UFC_EVENT_STORY_PREFIX):
        return ufc_event_display_name(story_key)
    return _resolve_story_title(story_key)[0]


def _make_theme_bundle_item(
    story_key: str, items: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The folded bundle, or None when the family shares no statable question.

    Returns None rather than folding on "N related markets" (D1 clause c):
    a group that cannot say what its members have in common is not a story, and
    its members are better off competing for their own slots — which is exactly
    where they were before this bundler ran.

    #4147 adds a second way to have no statable question: the family HAS an
    authored sentence, but its members span more than one season, so the
    sentence is false of the set. The outcome is deliberately the same
    `None` — clause (c) already says what to do with a group that cannot
    honestly say what its members have in common, and re-wording the header
    ("World Cup markets") would keep a card whose two rows answer two different
    questions. Splitting hands the reader "2030 FIFA World Cup Champion —
    France 12%", which is true.
    """
    items = _sanitize_bundle_members(items)
    if not items:
        return None
    # Members ranked by feed score (most feed-worthy leads the mini-ranked-peek);
    # the bundle competes for ONE slot scored by its best member.
    # Ruling 275 (#13100): the Oscars card leads with Best Picture, then Director,
    # Actor and Actress where held, ahead of craft categories on tied scores.
    if story_key == "story:oscars":
        ranked = sorted(items, key=oscars_market_rank_key)
    else:
        ranked = sorted(items, key=lambda it: float(it.get("score") or 0), reverse=True)
    if is_congress_control_story_key(story_key):
        if congress_control_bundle_members(story_key, ranked) is None:
            return None
    score = max(float(item.get("score") or 0) for item in ranked)
    sort_time = max(float(item.get("_sort_time") or 0) for item in ranked)
    label, title_source = _resolve_story_title(story_key)
    member_ids = [_futures_data(item).get("id") for item in ranked]
    member_names = [str(_futures_data(item).get("name") or "") for item in ranked]
    question, question_source = resolve_story_question(story_key, member_names)
    if story_key.startswith(GOLF_TOURNAMENT_STORY_PREFIX):
        resolved = _golf_tournament_bundle_copy(story_key, member_names)
        if resolved is None:
            return None
        label, question = resolved
        title_source = question_source = "golf_tournament"
    elif story_key.startswith(UFC_EVENT_STORY_PREFIX):
        # #2602/#6444. "What happens at UFC 331?" rather than the promotion-wide
        # "Who wins on the next card?" this family used to inherit. Two reasons
        # to phrase it this way and not "Who wins at UFC 331?": the card is named,
        # so the reader knows which night they are being asked about; and the
        # family legitimately holds off-card markets beside the fights (notice
        # 40 — "Will Donald Trump attend UFC 332?" belongs to UFC 332), of which
        # "who wins" is simply not true. It reuses the wording `_derive_race_label`
        # already gives a named occasion, so the voice is the house's, not a new one.
        label = ufc_event_display_name(story_key)
        if label is None:
            return None
        question = f"What happens at {label}?"
        title_source = question_source = "ufc_event"
    if not question:
        return None
    if _members_span_multiple_seasons(ranked):
        # Logged rather than silent: a family folding away is invisible on the
        # page (its members simply compete on their own), so ops needs the
        # reason or the next reader has to re-derive it from an absence.
        logger.info(
            "discover_bundle: refused a shared question across seasons",
            extra={
                "story_key": story_key,
                "question_source": question_source,
                "member_ids": member_ids,
                "seasons": sorted(
                    {s for s in map(_member_season, ranked) if s}
                ),
            },
        )
        return None
    public_items = [_public_member_item(item) for item in ranked]
    return {
        "type": "bundle",
        "score": score,
        "reason": question,
        "headline": label,
        "data": {
            "id": _theme_bundle_id(story_key, ranked),
            "title": label,
            "kind": "theme",
            "story_key": story_key,
            "shared_question": question,
            "item_count": len(ranked),
            "member_ids": member_ids,
            "items": public_items,
            "debug_bundles": {
                "grouped_by": "story_key",
                "story_key": story_key,
                "title_source": title_source,
                "question_source": question_source,
                "member_ids": member_ids,
                "member_names": [
                    _futures_data(item).get("name") for item in public_items
                ],
            },
        },
        "_sort_time": sort_time,
    }


#: A trailing parenthetical qualifier on a market title (#4479).
#:
#: Polymarket disambiguates its own catalogue in parentheses — "2026 Men's US Open
#: Winner (Tennis)" exists because it also lists a golf US Open. That suffix is
#: bookkeeping about the VENUE's catalogue, not part of the question, and Kalshi's
#: listing of the same question has no equivalent. It costs the pair a token on one
#: side only, which is a pure penalty in a Jaccard.
_TRAILING_QUALIFIER_RE = re.compile(r"\s*\(([^()]{1,24})\)\s*$")


def _drop_catalogue_note(title: str) -> str:
    """The title without a trailing "(Tennis)"; "(Party)" stays, it changes the ask (#1810)."""
    from app.utils.cross_source_matching import QUESTION_CHANGING_TOKENS

    note = _TRAILING_QUALIFIER_RE.search(title)
    if note and set(note.group(1).casefold().split()) & QUESTION_CHANGING_TOKENS:
        return title
    return _TRAILING_QUALIFIER_RE.sub("", title)


#: A leading edition year on a market title (#4479).
_LEADING_YEAR_RE = re.compile(r"^\s*(19|20)\d{2}\s+")

#: Any four-digit year anywhere in a title — used only to ask "does the OTHER side
#: name a year at all", never to decide that two years are the same.
_ANY_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")


#: Two rows resolving closer together than this cannot be two consecutive annual
#: editions of one title, which is the whole hazard removal 3 has to exclude
#: (#6537). Half a year, DERIVED from the yearly repeat it must separate and not
#: tuned against a specimen: the pair it admits resolves 90 days apart (a midterm
#: settles on election night at one venue and at the seating of Congress at the
#: other), the pair it must refuse — this year's Masters beside next year's —
#: resolves 365.
_SAME_CYCLE_MAX_DAYS = 182


def _resolution_year(data: dict[str, Any]) -> int | None:
    """The year a market resolves in, or None if it does not say."""
    raw = data.get("resolution_date")
    if not raw:
        return None
    match = _ANY_YEAR_RE.search(str(raw))
    return int(match.group(0)) if match else None


def _resolution_date(data: dict[str, Any]) -> datetime | None:
    """The instant a market resolves, or None if it does not say it parseably."""
    raw = data.get("resolution_date")
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None


def _resolve_within_one_cycle(data: dict[str, Any], other: dict[str, Any]) -> bool:
    """Do these two rows settle the SAME edition of a yearly question? (#6537)

    Answered from the two resolution dates and nothing else: if they are less
    than :data:`_SAME_CYCLE_MAX_DAYS` apart they cannot be consecutive annual
    editions, whatever their titles say. A row that does not state a parseable
    resolution date answers False — an absent date is not evidence.
    """
    left, right = _resolution_date(data), _resolution_date(other)
    if left is None or right is None:
        return False
    if (left.tzinfo is None) != (right.tzinfo is None):
        return False
    return abs((left - right).days) < _SAME_CYCLE_MAX_DAYS


def _resolve_in_stated_year(data: dict[str, Any], other: dict[str, Any], year: int) -> bool:
    """Do BOTH rows settle in the year the dated title names? (#8387)

    The evidence removal 2 already accepts for a leading year, offered to
    removal 3 beside :func:`_resolve_within_one_cycle`. Two consecutive annual
    editions of one title cannot both settle inside the same calendar year the
    title names, so this refuses exactly what the cycle window refuses on the
    specimens that window was written for (this year's Masters beside next
    year's; the House a half-year apart). It reaches the rows the window cannot:
    Kalshi's catch-all Dec 31 close against Polymarket's Jul 1 on one Oscars
    ceremony, 183 days apart and both in 2027.
    """
    return _resolution_year(data) == year and _resolution_year(other) == year


#: A field market's served outcomes are its top few, so "the same priced set"
#: is only reachable for a two-way race. A field agrees when this many are
#: priced on each side, the leader is the same, and at least two are shared.
_FIELD_MIN_PRICED = 3
_FIELD_MIN_SHARED = 2


#: Central-bank rate-decision outcome synonyms (#4082). Kalshi's FOMC board
#: (``KXFEDDECISION-*``) names its legs "Hike 25bps", "Fed maintains rate",
#: "Hike >25bps", "Cut 25bps", "Cut >25bps"; Polymarket's FOMC board (event
#: 27824) names its legs "25 bps increase", "No change", "50+ bps increase",
#: "25 bps decrease", "50+ bps decrease". Under the venues' own rules
#: ``50+ bps`` is equivalent to ``>25bps``: Kalshi ``KXFEDDECISION`` carries
#: ``custom_strike`` ``>25`` ("a 50-basis-point hike resolves Hike >25 to Yes"),
#: and Polymarket event 27824 rounds any unlisted change UP to the nearest 25
#: bps (whereas an exact ``50 bps`` leg is ``(25, 50]``, not ``(25, inf)``, and
#: is excluded). This alias table is a Removal-3 GATE signal only, never a price
#: join — even ``25 bps decrease`` <-> ``Cut 25bps`` differ for a sub-25 move
#: under Polymarket's round-up rule.
_RATE_DECISION_OUTCOME_ALIASES: dict[str, str] = {
    "fed maintains rate": "no change",
    "maintain current rate": "no change",
    "unchanged": "no change",
    "25 bps increase": "hike 25bps",
    "25bps increase": "hike 25bps",
    "hike 25 bps": "hike 25bps",
    "raise 25bps": "hike 25bps",
    "raise 25 bps": "hike 25bps",
    "25 bps decrease": "cut 25bps",
    "25bps decrease": "cut 25bps",
    "cut 25 bps": "cut 25bps",
    "lower 25bps": "cut 25bps",
    "lower 25 bps": "cut 25bps",
    "50+ bps increase": "hike >25bps",
    "50+bps increase": "hike >25bps",
    "hike more than 25bps": "hike >25bps",
    "50+ bps decrease": "cut >25bps",
    "50+bps decrease": "cut >25bps",
    "cut more than 25bps": "cut >25bps",
}


def _canonical_outcome_name(raw: Any) -> str:
    name = str(raw or "").strip().lower()
    return _RATE_DECISION_OUTCOME_ALIASES.get(name, name)


def _priced_leader(data: dict[str, Any]) -> str | None:
    """The name of the highest-priced outcome, lowercased, or None."""
    best: tuple[float, str] | None = None
    for outcome in data.get("top_outcomes") or ():
        if not isinstance(outcome, dict) or outcome.get("probability") is None:
            continue
        name = _canonical_outcome_name(outcome.get("name"))
        if not name:
            continue
        try:
            probability = float(outcome["probability"])
        except (TypeError, ValueError):
            continue
        if best is None or probability > best[0]:
            best = (probability, name)
    return best[1] if best else None


def _same_priced_outcomes(data: dict[str, Any], other: dict[str, Any]) -> bool:
    """Removal 3's row-level second signal: do the two rows price one question?

    Either the SAME priced outcome set (#6537 — the House's two parties), or,
    for a field, the same leader among at least :data:`_FIELD_MIN_PRICED` priced
    names on each side with :data:`_FIELD_MIN_SHARED` of them shared (#8387).
    Set equality over the served top three is structurally unreachable for a
    field: Polymarket spells Best Picture's runner-up "La Bola Negra" where Kalshi
    writes "The Black Ball", and a venue's third leg is whoever it happens to
    rank third. Two different fields rarely share a leader AND a second name;
    when they do (Best Picture beside Best Cinematography, both led by one film),
    the titles still differ and the matcher refuses them — this gate only ever
    runs beside it.
    """
    priced = _priced_outcome_names(data)
    other_priced = _priced_outcome_names(other)
    if not priced or not other_priced:
        return False
    if priced == other_priced:
        return True
    if len(priced) < _FIELD_MIN_PRICED or len(other_priced) < _FIELD_MIN_PRICED:
        return False
    leader = _priced_leader(data)
    return (
        leader is not None
        and leader == _priced_leader(other)
        and len(priced & other_priced) >= _FIELD_MIN_SHARED
    )


#: An award ceremony's plural nickname (#8387). Polymarket writes "Oscars 2027:
#: Best Picture Winner", Kalshi "Oscar Winner: Best Picture" — one ceremony, but
#: the plural costs the pair a token on one side only. A closed vocabulary, not a
#: plural rule: a generic "drop a trailing s" folds "World Series" onto "Serie A".
_CEREMONY_PLURAL_RE = re.compile(
    r"\b(oscar|grammy|emmy|tony|golden globe|bafta)s\b", re.IGNORECASE
)

#: Standard English month abbreviations (#4082). Kalshi's FOMC board writes
#: "Fed decision in Sep 2026?" ("Jul", "Oct", "Nov", "Dec") where Polymarket
#: writes "Fed Decision in September?" ("July", "October", "November",
#: "December"). Expanded pairwise — ONLY when the other title already spells the
#: same month out in full — so a title whose partner does not name that full
#: month is untouched.
_MONTH_ABBREV_TO_FULL: dict[str, str] = {
    "jan": "January",
    "feb": "February",
    "mar": "March",
    "apr": "April",
    "jun": "June",
    "jul": "July",
    "aug": "August",
    "sep": "September",
    "sept": "September",
    "oct": "October",
    "nov": "November",
    "dec": "December",
}
_MONTH_ABBREV_RE = re.compile(
    r"\b(" + "|".join(_MONTH_ABBREV_TO_FULL) + r")\.?(?=\s|[?.,;:!)]|$)",
    re.IGNORECASE,
)


def _expand_shared_month_abbreviations(title: str, other_title: str) -> str:
    """Expand a month abbreviation in ``title`` only when ``other_title`` names
    that same month in full (#4082)."""
    if not title or not other_title:
        return title
    other_lower = other_title.lower()

    def _replace(match: re.Match[str]) -> str:
        full = _MONTH_ABBREV_TO_FULL[match.group(1).lower()]
        if re.search(rf"\b{full.lower()}\b", other_lower):
            return full
        return match.group(0)

    return _MONTH_ABBREV_RE.sub(_replace, title)


def _priced_outcome_names(data: dict[str, Any]) -> frozenset[str]:
    """The names of the outcomes a card actually PRICES, lowercased (#6537).

    PRICED, not all: Polymarket's "Which party will win the House in 2026?"
    carries seven legs a reader never sees — ``Party A`` … ``Party F`` and
    ``Other``, every one with a NULL probability — beside the two it prices. A
    naive "same outcomes" test reads that as a different question; the card
    renders a single 88% hero off its priced legs, and so does its Kalshi twin.
    """
    names = set()
    for outcome in data.get("top_outcomes") or ():
        if not isinstance(outcome, dict) or outcome.get("probability") is None:
            continue
        name = _canonical_outcome_name(outcome.get("name"))
        if name:
            names.add(name)
    return frozenset(names)


def _comparison_title(data: dict[str, Any], other: dict[str, Any]) -> str:
    """The title to hand the matcher, with two venue artefacts removed (#4479).

    A PAIRWISE function, not a normalizer: what may be dropped from one title
    depends on what the other title says. Both removals are conservative in the
    direction that matters — a deduper that over-pairs DELETES a card the reader
    wanted, so each one is gated on evidence from the other row rather than
    applied unconditionally.

    1. **A trailing parenthetical qualifier**, always. ``(Tennis)`` on Polymarket's
       "2026 Men's US Open Winner (Tennis)" disambiguates that venue's own
       catalogue against its golf US Open; Kalshi's listing of the identical
       question carries nothing equivalent. Dropped on both sides so the rule is
       symmetric.

    2. **A leading edition year, but ONLY when the other title names no year at
       all AND both rows resolve in that same year.** The year is load-bearing
       whenever both sides carry one: "2027 FIFA Women's World Cup Champion"
       beside "2030 FIFA World Cup Champion" is two different tournaments, and
       the matcher's own ``left_num != right_num`` guard refuses it. That guard
       is untouched here — this only reaches the case where one venue dates its
       title and the other leaves the edition implicit, and the resolution dates
       agree that they mean the same edition. Without the resolution-date check
       an undated "Masters Winner" for next year's edition would fold onto a
       dated one for this year's.

    3. **A year ANYWHERE in the title, on four gates that must all hold** (#6537).
       Removal 2 reaches an edition PREFIX; a year can also sit inside the
       sentence as a qualifier, and then it is not naming an edition at all:
       Kalshi's "Which party will win the U.S. House?" and Polymarket's "Which
       party will win the House **in 2026**?" are one question — same midterms,
       same two priced parties, 86% beside 88% two cards apart on one Discover
       load — and the matcher's ``left_num != right_num`` guard refuses them
       because one side carries ``2026`` and the other carries nothing.

       That guard is still untouched, and deliberately: it is what keeps "Fed
       rate hike in 2026?" apart from "Fed rate hike in 2027?" and every
       ``Above 40`` rung apart from ``Above 50``. This reaches only the case
       where one side is SILENT about the year, and it must clear all four:

       * the title names exactly one year, and the other title names none —
         two stated years are two questions, always;
       * the dated row's own resolution year is that year or the next, so the
         venue's date agrees with the venue's title;
       * the two rows resolve inside one cycle (:func:`_resolve_within_one_cycle`)
         — this is what refuses the undated "Masters Winner" beside a dated one
         a year later, the hazard removal 2's tighter date check exists for;
       * the two rows price the SAME outcome names, non-empty — the independent,
         row-level second signal a title match is only a candidate without.

       The four rows on the same page that come closest to this shape all stay
       refused, three of them on the first gate alone: ``#1 Paid App`` beside
       ``#2``, the 2027 Women's World Cup beside the 2030 men's, the U.S. House
       beside the U.S. Senate, Ankara's high temperature beside Dallas's.

       #8387 widened two of the four, each by an arm with its own evidence
       rather than a moved number: the same-edition gate also accepts both rows
       settling in the stated year (:func:`_resolve_in_stated_year`), and the
       outcome gate also accepts a field agreement (:func:`_same_priced_outcomes`).
       ``_SAME_CYCLE_MAX_DAYS`` is untouched.

    4. **An award ceremony's plural nickname**, always, on both sides (#8387):
       ``Oscars`` -> ``Oscar``. A substitution, not a removal, so it can add ONE
       shared token to a pair; ``could_be_same_question``'s floor of 2 is one
       below the near arm's 3, so the prefilter still never hides a pair this
       rewrite lets the matcher pair.

    5. **A month abbreviation whose partner spells that same month out in full,
       when both rows resolve inside one cycle** (#4082): ``Sep`` -> ``September``
       when the other title already contains ``September`` and
       :func:`_resolve_within_one_cycle` holds ("Fed decision in Sep 2026?"
       beside "Fed Decision in September?"). Pairwise and resolution-gated, so a
       title whose partner names a different month, no month at all, or resolves
       in a different year ("Fed decision in Sep?" 2026 beside "Fed Decision in
       September?" 2027) is untouched. Note on the prefilter bound:
       ``could_be_same_question`` documents the ceremony plural as one
       substitution; month expansion is a second substitution and can rewrite
       two or more tokens when a title names multiple abbreviated months ("Sep
       or Oct" -> "September or October"), so Removal 5 relies on the raw titles
       already sharing at least two non-month tokens (such as ``fed`` and
       ``decision``) to pass ``could_be_same_question``'s 2-token floor before
       ``_comparison_title`` runs.

    WHY THIS IS NOT A THRESHOLD MOVE, measured on the 23 same-bundle pairs served
    on page one at 13:30 PT 2026-09-09:

    ==========================================  =======  ===========  ==========
    pair                                        jaccard  containment  verdict
    ==========================================  =======  ===========  ==========
    2026 Men's US Open Winner (Tennis)
      vs US Open Men's Singles Winner             0.625        0.833  DUPLICATE
    US Open Men's Singles Winner
      vs US Open Women's Singles Winner           0.714        0.833  must refuse
    ==========================================  =======  ===========  ==========

    **The duplicate scores LOWER than the control that must never fold.** No
    relaxation of the 0.72 / 0.85 thresholds can separate them; one that admits
    0.625 admits 0.714 and deletes the women's draw. Only making the two titles
    comparable BEFORE they are scored does. After this function the same three
    pairs read 0.833 (duplicate, folds) / 0.714 (men-vs-women, unchanged and
    refused) / 0.571 (dated men's vs women's, refused), which is separation with
    room in it rather than a tuned threshold.

    Deliberately at the bundler and not inside ``is_same_question``: that function
    is shared with the category-page spotlight, #4446 recorded that widening it
    "would move three category pages", and it takes two strings — it cannot see
    the resolution dates that gate removal 2. The blast radius of this stays
    inside the one caller that has the evidence.
    """
    title = str(data.get("name") or "")
    other_title = str(other.get("name") or "")

    title = _drop_catalogue_note(title)
    other_stripped = _drop_catalogue_note(other_title)

    if _LEADING_YEAR_RE.match(title) and not _ANY_YEAR_RE.search(other_stripped):
        year = int(_LEADING_YEAR_RE.match(title).group(0).strip())
        if _resolution_year(data) == year and _resolution_year(other) == year:
            title = _LEADING_YEAR_RE.sub("", title, count=1)

    if _ANY_YEAR_RE.search(title) and not _ANY_YEAR_RE.search(other_stripped):
        years = {match.group(0) for match in _ANY_YEAR_RE.finditer(title)}
        if len(years) == 1:
            year = int(years.pop())
            if (
                _resolution_year(data) in (year, year + 1)
                and (
                    _resolve_within_one_cycle(data, other)
                    or _resolve_in_stated_year(data, other, year)
                )
                and _same_priced_outcomes(data, other)
            ):
                title = _ANY_YEAR_RE.sub("", title).strip()

    if _resolve_within_one_cycle(data, other):
        title = _expand_shared_month_abbreviations(title, other_stripped)
        m_stop = _TENNIS_TOUR_STOP_RE.match(title)
        if m_stop is not None:
            tour = m_stop.group("tour")
            stop = m_stop.group("stop").strip()
            tail = m_stop.group("tail").strip()
            other_low = other_stripped.lower()
            if (
                tour.lower() in other_low
                and stop.lower() in other_low
                and "tennis:" not in other_low
            ):
                title = f"{tour} {stop} {tail}"
    return _CEREMONY_PLURAL_RE.sub(lambda m: m.group(1), title)


_TENNIS_TOUR_STOP_RE = re.compile(
    r"^\s*(?P<tour>WTA|ATP)\s+Tennis:\s*(?P<stop>[^,]+?),\s*(?P<country>[^,]+?)(?:,|\s+)\s*(?P<tail>Winner\b.*)$",
    re.IGNORECASE,
)


_LISTING_QUALIFIER_RE = re.compile(r"\s*\(([^()]*)\)\s*\Z")


def _norm_title(data: dict[str, Any]) -> str:
    return " ".join(str(data.get("name") or "").split()).casefold()


def _same_listing_with_a_qualifier(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """One venue's two listings of ONE market, told apart only by a note in
    brackets at the END of one title — Saturday's sheet, seat 26: "Anthropic IPO
    Closing Market Cap" at 46% and "Anthropic IPO Closing Market Cap (Middle
    Brackets)" at 51% in one card. Different bracket sets, so they cannot be
    blended (Alex's "near"), but two rows for one market is the duplicate the
    card exists to fold: the better-ranked one stays.

    The rule is narrow on purpose: one title must be EXACTLY the other plus a
    trailing "(...)". Brackets inside a title name the thing itself — Monday's
    relegation card lists "Will Estudiantes (LP) be relegated ..." and "Will
    Estudiantes (RC) ...", two different clubs — and "Men's ... (Tennis)" vs
    "Women's ... (Tennis)" differ outside the brackets, so neither ever folds."""
    if str(a.get("source") or "") != str(b.get("source") or ""):
        return False
    ta, tb = _norm_title(a), _norm_title(b)
    if not ta or not tb or ta == tb:
        return False
    short, long_ = (ta, tb) if len(ta) < len(tb) else (tb, ta)
    match = _LISTING_QUALIFIER_RE.search(long_)
    return bool(match) and bool(match.group(1).strip()) and long_[: match.start()].strip() == short


def _dedupe_same_question_members(
    members: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split a story cluster into (kept, folded): one row per question.

    #4446 — a card whose whole job is to fold a family was serving the family's
    duplicates. On production 2026-09-09 the World Cup bundle carried BOTH
    Kalshi's "2027 FIFA Women's World Cup Champion" and Polymarket's "FIFA
    Women's World Cup 2027 Winner", two rows apart, in the collapsed peek (all
    three members render above the fold at ``PEEK_COUNT = 5``); the Fed & Rates
    bundle carried the same shape. That is the standing ruling read backwards —
    "the blend is the product: one number per question" — and the feed audit
    target is ``duplicate-family-rate@20=0``.

    Two gates, and BOTH are required:

    * the venues differ. Two questions from ONE venue are that venue's own
      distinct listings, and folding them is not ours to do.
    * :func:`is_same_question` pairs the titles — the matcher's own two passes,
      whose discrimination against the neighbours this bundler actually serves
      is measured in that function's docstring and bound by its tests.

    Why not ``canonical_market_key``, which is on the wire and looks purpose-built:
    it is a ``category:league:type:year`` BUCKET, not a question key, and the
    census that checked said so loudly. Of the 8 keys served more than once on
    page one that day, exactly ONE pair was a real duplicate; the same key held
    the Oscar beside the Grammy, the Texas Senate beside the New York Governor,
    three different NASCAR series, and — inside a single bundle — the men's US
    Open beside the women's. Deduping on it would have deleted the women's US
    Open from the Grand Slam card.

    The FIRST member of a matched pair survives: ``members`` arrives in feed
    rank order, so the survivor is the better-ranked row, which is also the one
    the bundle's own question and score were derived from.

    #4479 — THE TITLES ARE COMPARED AFTER :func:`_comparison_title`, not raw. The
    first read taken after #4446 deployed found the next instance of this class one
    bundle over: the Grand Slam card rendered the men's US Open TWICE, Polymarket's
    "2026 Men's US Open Winner (Tennis)" at Zverev 46% beside Kalshi's "US Open
    Men's Singles Winner" at Zverev 30%, two rows apart under "Who wins the Slam?".
    Two numbers for one question, sixteen points apart, both rows advertising
    ``sources: [kalshi, polymarket]``. The raw titles are refused by the matcher and
    correctly so — the pair scores 0.625 while the men's-vs-women's pair that must
    NEVER fold scores 0.714, so no threshold separates them. See that function.
    """
    from app.utils.cross_source_matching import is_same_question

    kept: list[dict[str, Any]] = []
    folded: list[dict[str, Any]] = []
    for item in members:
        data = _futures_data(item)
        source = str(data.get("source") or "")
        duplicate = any(
            (
                str(_futures_data(k).get("source") or "") != source
                and is_same_question(
                    _comparison_title(_futures_data(k), data),
                    _comparison_title(data, _futures_data(k)),
                )
            )
            or _same_listing_with_a_qualifier(_futures_data(k), data)
            for k in kept
        )
        (folded if duplicate else kept).append(item)
    return kept, folded


def fold_same_question_cards(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop a standalone card that asks a question an earlier card already asked.

    #6400 — :func:`_dedupe_same_question_members` above has folded cross-venue
    duplicates INSIDE a bundle since #4446, and the standalone card list has
    never been asked the same question. On production 2026-09-15 Discover dealt
    Polymarket's "Brazil Presidential Election" (Flávio Bolsonaro 52%) and
    Kalshi's "Brazil Presidential election winner?" (Flávio Bolsonaro 54%) as
    two cards 1,156 px apart on one load, ranks 6 and 7 of the served payload.
    Polymarket's own Gamma record for event 45915 settles that they are one
    question — *"resolve according to the listed candidate that wins this
    election … includes any potential second round"* — which is exactly what
    Kalshi's ``KXBRPRES-26`` asks.

    The two caps that DO run on this list cannot see such a pair, and neither is
    broken: ``diversify_quality_families(exact_family_cap=1)`` keys on the
    normalized NAME, so one trailing word ("winner") is a second family, and the
    story cap cannot fire because ``_subnational_election_story_key`` returns
    ``None`` for anything presidential — a national race deliberately is not a
    local election. An exact-name cap is a same-WORDING cap, and a cross-venue
    duplicate is by definition differently worded.

    Same two gates as the bundle sibling, for the same reasons, and BOTH are
    required: the venues differ, and :func:`is_same_question` pairs the titles
    after :func:`_comparison_title`. Not a third mechanism — the discrimination
    this leans on is the one measured in that predicate's docstring and bound by
    its tests, and the standing ruling behind both is one number per question.

    Differences from the sibling, which is why this is not the same function:

    * it walks a MIXED list — events, bundles, concepts and tournaments pass
      through untouched, and only ``type: "futures"`` items are compared;
    * it runs on a list two orders of magnitude longer than a bundle's members,
      so it carries :func:`could_be_same_question` as a prefilter (see there for
      why excluding on shared tokens cannot hide a pair);
    * one malformed card must never wipe the pass (#1091 / gotcha 42), so a
      comparison that raises KEEPS the card and moves on.

    ``items`` arrives in rank order, so the survivor is the better-ranked card —
    the same contract the sibling states.
    """
    from app.utils.cross_source_matching import (
        could_be_same_question,
        is_same_question,
        same_question_tokens,
    )

    kept: list[dict[str, Any]] = []
    # Parallel to `kept`, holding (source, tokens, data) for the futures entries
    # only — `None` for every other card type, so indexes stay aligned and a
    # non-futures card is skipped by a single identity check.
    kept_keys: list[tuple[str, frozenset[str], dict[str, Any]] | None] = []

    for item in items:
        data = _futures_data(item)
        if not data:
            kept.append(item)
            kept_keys.append(None)
            continue

        source = str(data.get("source") or "")
        tokens = same_question_tokens(str(data.get("name") or ""))

        duplicate = False
        for key in kept_keys:
            if key is None:
                continue
            kept_source, kept_tokens, kept_data = key
            if kept_source == source:
                continue
            if not could_be_same_question(kept_tokens, tokens):
                continue
            try:
                duplicate = is_same_question(
                    _comparison_title(kept_data, data),
                    _comparison_title(data, kept_data),
                )
            except Exception:  # pragma: no cover - defensive, see docstring
                logger.warning(
                    "Discover: same-question fold skipped a pair (%r vs %r)",
                    kept_data.get("name"),
                    data.get("name"),
                    exc_info=True,
                )
                duplicate = False
            if duplicate:
                break

        if duplicate:
            continue
        kept.append(item)
        kept_keys.append((source, tokens, data))

    return kept


def _with_story_overflow(
    members: list[dict[str, Any]],
    story_key: str,
) -> list[dict[str, Any]]:
    """Append the upstream story cap's surplus to a cluster's ranked members (#7426).

    ``diversify_quality_families`` hangs the items its per-story cap rejected off
    every survivor of that story under ``_story_overflow_members`` (one shared
    list, so losing any single carrier does not lose the reserve). They are not
    in ``items`` and therefore cannot be emitted as standalone cards; the only
    thing they can do is fill seats in a bundle that forms.

    Order is preserved — ranked members first, then the surplus in its own ranked
    order — so the slice to ``max_items_per_bundle`` still keeps the strongest,
    and a member already present is never added twice.
    """
    seen = {_item_id(item) for item in members}
    topped = list(members)
    for item in members:
        for surplus in item.get("_story_overflow_members") or ():
            if not isinstance(surplus, dict):
                continue
            surplus_id = _item_id(surplus)
            if surplus_id in seen:
                continue
            # The carriers ARE this story's survivors, so this holds by
            # construction — asserted anyway because the two sides key on
            # different functions (`_quality_story_key` upstream,
            # `_theme_story_key` here) and a silent cross-story seat is the one
            # way this could put an unrelated question on the card.
            if _theme_story_key(surplus) != story_key:
                continue
            if not _theme_member_eligible(surplus):
                continue
            # #7552. The reserve can only fill seats, so an evicted surplus row
            # is not lost — the seat goes to a member that answers the question.
            if not _member_answers_story_question(story_key, surplus):
                continue
            if not _member_fits_story(story_key, surplus):
                continue
            seen.add(surplus_id)
            topped.append(surplus)
    return topped


def assemble_story_theme_bundles(
    items: list[dict[str, Any]],
    *,
    min_items: int = 2,
    max_items_per_bundle: int = 6,
) -> list[dict[str, Any]]:
    """Cap-and-FOLD ANY eligible story cluster into one expandable theme bundle.

    Replaces the scatter (N separate same-story cards) with ONE ``type:bundle``
    item (``kind="theme"``) that carries the members ranked for a mini-ranked-peek
    and full expansion. The bundle takes a single feed slot scored by its best
    member. A cluster with fewer than ``min_items`` eligible members is left
    untouched.

    Queue 307 generalized this from a two-key geopolitics allowlist to an
    eligibility predicate: a cluster folds iff its ``story_key`` is non-null
    (:func:`_theme_story_key`) and its members pass :func:`_theme_member_eligible`.
    Orthogonal to the comparison bundler and to the awards/``group_id`` bundler;
    a market belongs to at most one.

    On ``min_items`` — WHY THE DEFAULT IS 2, NOT 3
    ----------------------------------------------
    Queue 307 specified ``min_items=3``. That is not reachable for most stories,
    because this bundler runs at ``feed.py:2168``, i.e. AFTER the per-story
    diversity caps have already thinned the tail at ``feed.py:6972-6977``
    (``diversify_quality_families``). Those caps are the binding constraint, and
    several are BELOW 3::

        story:us_2028_election    cap 2  -> a 3-pack can never form
        story:russia_ukraine      cap 2  -> a 3-pack can never form
        story:ai                  cap 2  -> a 3-pack can never form
        story:macro_rates         cap 3
        story:middle_east_conflict cap 4
        (unlisted keys)           cap 5  (story_family_cap default)

    So ``min_items=3`` would BREAK the existing ``story:russia_ukraine`` bundle
    (which folds at 2 today) and would never produce the ``story:us_2028_election``
    pack the queue named as its headline payoff. Keeping the default at 2
    preserves current behaviour exactly and lets every newly-eligible key fold.
    Raising it is a one-argument change once the upstream caps are revisited.

    THE CAPS ARE NO LONGER THE BINDING CONSTRAINT ON MEMBERSHIP (#7426)
    -------------------------------------------------------------------
    They still decide whether a cluster reaches ``min_items`` and folds at all —
    everything above stands. What changed is what happens to the tail: the caps
    now hand their surplus down under ``_story_overflow_members`` and
    :func:`_with_story_overflow` spends it here, so a bundle that forms can seat
    up to ``max_items_per_bundle`` distinct questions rather than only as many as
    the slot budget let through. ``story:middle_east_conflict`` was serving four
    members in one slot while ~25 eligible questions competed for those four
    seats. The reserve cannot create a bundle, only enlarge one.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        if not _theme_member_eligible(item):
            continue
        story_key = _theme_story_key(item)
        if story_key is None:
            continue
        # #7552. Before `min_items`, so a family whose answering members are too
        # few to fold never forms on the strength of rows that do not answer it.
        if not _member_answers_story_question(story_key, item):
            continue
        # #9925: an "Oscar" who is a boxer is not an awards-season member.
        if not _member_fits_story(story_key, item):
            continue
        groups.setdefault(story_key, []).append(item)

    bundle_by_story: dict[str, dict[str, Any]] = {}
    represented_ids: set[str] = set()
    # Duplicates folded into a survivor that goes out as its own card (no
    # bundle formed): never emitted, so the survivor is the only copy.
    folded_into_single: set[str] = set()
    for story_key, members in groups.items():
        if len(members) < min_items:
            continue
        # #7426: top up from the upstream story cap's surplus. Deliberately AFTER
        # the `min_items` test on the ranked members, so the reserve can only
        # enlarge a bundle that was going to form anyway — it can never conjure
        # one, which is what keeps the cap-1 and cap-2 dials (`drake_iceman`,
        # `russia_ukraine`, `ai`) meaning what they mean today.
        members = _with_story_overflow(members, story_key)
        oscar_folded: list[dict[str, Any]] = []
        if story_key == "story:oscars":
            # Run Oscars major-slot dedup BEFORE `_dedupe_same_question_members`
            # so a priced/newer market (e.g. 5869749) always beats an unpriced/older
            # twin (e.g. 109566) claiming the same slot regardless of static score.
            ordered_oscars = sorted(members, key=oscars_market_rank_key)
            seen_oscar_slots: set[str] = set()
            deduped_oscars: list[dict[str, Any]] = []
            for oscar_item in ordered_oscars:
                slot = oscars_award_slot(_futures_data(oscar_item).get("name"))
                if slot is not None:
                    if slot[1] in seen_oscar_slots:
                        oscar_folded.append(oscar_item)
                        continue
                    seen_oscar_slots.add(slot[1])
                deduped_oscars.append(oscar_item)
            members = deduped_oscars
        # The same question from two venues is ONE row (#4446). Folded BEFORE the
        # cap so a duplicate does not spend a member slot the next distinct
        # question could have had.
        members, folded = _dedupe_same_question_members(members)
        if oscar_folded:
            folded = oscar_folded + folded
        pre_sanitize_ids = {_item_id(it): it for it in members}
        members = _sanitize_bundle_members(members)
        kept_ids_after_sanitize = {_item_id(it) for it in members}
        for iid, dropped in pre_sanitize_ids.items():
            if iid not in kept_ids_after_sanitize:
                folded.append(dropped)
        if story_key == "story:oscars":
            members = sorted(members, key=oscars_market_rank_key)
        if is_congress_control_story_key(story_key):
            verified_members = congress_control_bundle_members(
                story_key, members, folded
            )
            if verified_members is None:
                continue
            members = verified_members
        if len(members) < min_items:
            # Monday's render (Nov 16, seat 22): "IPOs" held only Polymarket's two
            # Anthropic market-cap listings. Folding one left one member, no card
            # formed, and BOTH came back as standalone cards at 45% and 51%. A
            # venue's second listing of ONE market goes with the card: the
            # survivor emits on its own below. Two venues' copies of a question
            # keep #4446's floor (both ship) — that fold is not this one.
            folded_into_single.update(
                _item_id(f) for f in folded
                if any(_same_listing_with_a_qualifier(_futures_data(k), _futures_data(f)) for k in members)
            )
            continue
        chosen = members[:max_items_per_bundle]
        if len(chosen) < min_items:
            continue
        repaired_chosen, narrowed_hit = repair_lopsided_group(
            chosen,
            fallback_pool=members[max_items_per_bundle:],
            traits=ALL_CALL_217_TRAITS,
            min_members=max(2, min_items),
            target_count=min(len(members), max_items_per_bundle),
            id_fn=_item_id,
        )
        if repaired_chosen is None:
            continue
        chosen = repaired_chosen
        if len(chosen) < min_items:
            continue
        if is_congress_control_story_key(story_key):
            if congress_control_bundle_members(story_key, chosen, folded) is None:
                continue
        bundle = _make_theme_bundle_item(story_key, chosen)
        if bundle is None:
            # No statable shared question — leave the members unfolded rather
            # than spend a slot on "N related markets" (D1 clause c, #4066).
            continue
        bundle = _apply_call_217_narrowed_bundle_copy(bundle, narrowed_hit)
        bundle_by_story[story_key] = bundle
        represented_ids.update(_item_id(item) for item in chosen)
        # A folded duplicate is REPRESENTED by the row that survived it, not
        # dropped: without this it would fall through the emit loop below and
        # come back as its own standalone card, which moves the duplicate down
        # the page instead of removing it. Only claimed once the bundle actually
        # formed — a cluster that could not state a shared question keeps every
        # member, duplicate included, because there is no surviving row to
        # represent it.
        represented_ids.update(_item_id(item) for item in folded)

    if not represented_ids and not folded_into_single:
        return items

    emitted: set[str] = set()
    output: list[dict[str, Any]] = []
    for item in items:
        if _item_id(item) in folded_into_single:
            continue
        if _item_id(item) not in represented_ids:
            output.append(item)
            continue
        story_key = _theme_story_key(item)
        bundle = bundle_by_story.get(story_key) if story_key else None
        if bundle is None:
            # Defensive (gotcha #42): a member we can no longer resolve to its
            # bundle is emitted as its own card rather than silently dropped.
            output.append(item)
            continue
        if story_key in emitted:
            continue
        emitted.add(story_key)
        output.append(bundle)

    return output


# Back-compat alias: slice 1 shipped this name and ``feed.py`` imports it.
# Kept so the generalization needs no import churn at the call site.
assemble_geopolitics_theme_bundles = assemble_story_theme_bundles


# ── Theme bundles (awards / competition archetype — Phase 1, slice 3) ──────────
#
# Entertainment award/competition futures (e.g. "Who wins Best Picture?" with N
# nominee sub-markets) already share a ``FuturesMarket.group_id`` (set during
# Polymarket polling as ``polymarket:{event_id}``). Today ``_dedupe_futures_by_
# group_id`` collapses the whole race to ONE surviving card and DROPS the rest —
# the multi-angle richness is lost. This bundler folds the full race into one
# expandable ``type:bundle`` ``kind="theme"`` item (same shape slice 1 emits),
# keyed on ``group_id`` instead of ``story_key``.
#
# The dropped same-group siblings are preserved by the dedupe step on the
# surviving item under the private ``_grouped_members`` key (stripped from the
# default-feed response); this bundler reconstructs the full race from the
# survivor + its stashed siblings. Discover-mode only, like slice 1.


def _is_entertainment(item: dict[str, Any]) -> bool:
    data = _futures_data(item)
    category = data.get("llm_sport_category") or data.get("sport") or ""
    return str(category).strip().lower() == "entertainment"


def _grouped_members(item: dict[str, Any]) -> list[dict[str, Any]]:
    members = item.get("_grouped_members")
    return members if isinstance(members, list) else []


def _award_members_for(item: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Full race member set for an entertainment group_id survivor, or None.

    Returns ``[survivor] + dropped_siblings`` when this item is the surviving
    card of an entertainment ``group_id`` cluster with at least one dropped
    sibling (≥2 members total). Non-entertainment / no-group / single-member
    items return None.
    """
    if not _is_entertainment(item):
        return None
    data = _futures_data(item)
    if not data.get("group_id"):
        return None
    siblings = _grouped_members(item)
    if not siblings:
        return None
    cleaned = _sanitize_bundle_members([item, *siblings])
    return cleaned if len(cleaned) >= 2 else None


_LABEL_LEAD_RE = re.compile(r"^(will|the|a|an)\s+", re.I)


def _name_tokens(name: str) -> list[str]:
    return re.sub(r"[^\w\s]", " ", (name or "").lower()).split()


def _contains_subseq(tokens: list[str], seq: list[str]) -> bool:
    n = len(seq)
    if n == 0 or n > len(tokens):
        return False
    return any(tokens[i : i + n] == seq for i in range(len(tokens) - n + 1))


def _shared_member_phrase(names: list[str]) -> str | None:
    """The longest contiguous word run present in EVERY member name, or None.

    The strict half of `_derive_race_label`: a phrase the members demonstrably
    share, with no fallback to one member's own title. Runs shorter than two
    words are not evidence of a shared subject ("the", "2026"), so they return
    None. Factored out for `resolve_story_question`, which must be able to tell
    "these belong together and here is why" from "these were adjacent".
    """
    cleaned = [n.strip() for n in names if n and n.strip()]
    if len(cleaned) < 2:
        return None
    token_lists = [_name_tokens(n) for n in cleaned]
    base = min(token_lists, key=len)
    best: list[str] = []
    for i in range(len(base)):
        for j in range(len(base), i + len(best), -1):
            seq = base[i:j]
            if len(seq) <= len(best):
                break
            if all(_contains_subseq(tl, seq) for tl in token_lists):
                best = seq
                break
    if len(best) < 2:
        return None
    phrase = _LABEL_LEAD_RE.sub("", " ".join(best)).rstrip("? ").strip()
    return phrase or None


def _derive_race_label(names: list[str]) -> str:
    """Derive a race/group label from member names.

    Uses the longest contiguous word run shared by ALL member names (the common
    race phrase, e.g. "best actor at the 99th academy awards"); falls back to the
    shortest member name. Best-effort — the mini-ranked-peek members disambiguate.

    🔴 THE FALLBACK MAKES THIS WRONG FOR ANY CALLER THAT HAS NOT ALREADY PROVEN
    ITS MEMBERS BELONG TOGETHER. Callers keying on `group_id` have; a story-key
    cluster has not. Those want `_shared_member_phrase` above.

    🔴 AND "BELONG TOGETHER" WAS NEVER ENOUGH TO NAME A CONTEST. The paragraph
    above cleared `group_id` callers, and that clearance was read as licence to
    wrap this label in `f"Who wins {label}?"`. Proving the members are one
    Polymarket event does NOT prove the phrase they share is a noun phrase
    naming something anyone WINS: measured over all 48 live entertainment
    clusters, this returns "Have a" (24 members), "In 2026", "1", "Be evicted"
    and "Mark Ruffalo as Hulk" (the shortest-member fallback, inside a
    `group_id` caller). So this stays what it is — a SHORT CHIP LABEL, best
    effort — and no caller may build a sentence out of it. The question comes
    from `_award_group_question`, which reads the venue's own parent market.
    """
    cleaned = [n.strip() for n in names if n and n.strip()]
    if not cleaned:
        return "Related markets"
    shared = _shared_member_phrase(cleaned)
    if shared:
        label = shared
    else:
        label = min(cleaned, key=len)
    label = _LABEL_LEAD_RE.sub("", label).rstrip("? ").strip()
    if not label:
        return "Related markets"
    label = label[:80].strip()
    return label[:1].upper() + label[1:]


def _award_group_question(members: list[dict[str, Any]]) -> str | None:
    """The VENUE'S OWN question for a Polymarket event cluster, or None.

    A Polymarket event stores its question once, on the parent row
    (`group_type="polymarket_event"`), and prices it on the children
    (`polymarket_sub_market`). That parent name is the question the members are
    all answers to, authored by the venue — "Who will be evicted from Big
    Brother? (Week 10)", "Which characters will appear in Avengers: Doomsday?",
    "Oscars 2027: Best Actor Nominations". We never have to derive it, and any
    derivation we attempt is strictly worse than reading it.

    🔴 THIS REPLACES `f"Who wins {label}?"`, WHICH WAS A CLAIM WE MANUFACTURED
    AND MOST OF THESE MARKETS CONTRADICT. Of the 48 live entertainment clusters
    (production, 2026-09-15), the template asserted a contest-with-a-winner over
    markets pricing who is EVICTED, who DIES ("Who wins Witcher season 5?"), who
    is merely NOMINATED, who PARTICIPATES and who is CAST — and it read as
    nonsense on the fragments `_derive_race_label` returns ("Who wins Have a?",
    "Who wins 1?"). The live specimen was "Who wins Be evicted?" on Discover
    page one, over four Big Brother eviction markets, with the most-likely
    EVICTEE shown at 62% under the word "wins".

    Why the discriminator is `group_type` and not `market_type`: the parent is
    whichever row carries the Polymarket EVENT id in `external_id` while the
    children carry condition hashes, and `group_type` records exactly that.
    `market_type` does not — it reads `unshaped` on the "#1 Show on Netflix"
    parent and `field` on that cluster's child, picking the wrong row. Measured
    over the same 48 clusters: `group_type` names exactly one parent in 47 and
    agrees with the `external_id` anchor on 47/47; the 48th has no parent row at
    all, and that is the `None` below.

    None means we cannot state the question, NOT that the bundle dies: the
    caller still folds, and both bundle cards already render the member count
    when `shared_question` is absent. #4147 ruled that trade explicitly — an
    uninformative count is honest, a wrong sentence is not.
    """
    authored = [
        _futures_data(item).get("name")
        for item in members
        if str(_futures_data(item).get("group_type") or "") == "polymarket_event"
    ]
    names = [str(name).strip() for name in authored if name and str(name).strip()]
    if len(names) != 1:
        return None
    return names[0]


def _make_awards_bundle_item(
    group_id: str, members: list[dict[str, Any]]
) -> dict[str, Any]:
    members = _sanitize_bundle_members(members)
    ranked = sorted(members, key=lambda it: float(it.get("score") or 0), reverse=True)
    score = max(float(item.get("score") or 0) for item in ranked)
    sort_time = max(float(item.get("_sort_time") or 0) for item in ranked)
    member_ids = [_futures_data(item).get("id") for item in ranked]
    names = [str(_futures_data(item).get("name") or "") for item in ranked]
    # The chip's short subject. Best effort and NOT a sentence — see the 🔴 on
    # `_derive_race_label`. The chip is `whitespace-nowrap`, so the venue's full
    # question cannot go here; it goes in the heading below.
    label = _derive_race_label(names)
    # D1 clause c (#4066): the heading is the one sentence saying why these
    # members belong together. It is the venue's own parent question, or absent.
    question = _award_group_question(ranked)
    return {
        "type": "bundle",
        "score": score,
        "reason": question or "",
        "headline": label,
        "data": {
            "id": f"theme:{group_id}:{'-'.join(str(m) for m in member_ids)}",
            "title": label,
            "kind": "theme",
            "shared_question": question,
            "group_id": group_id,
            "item_count": len(ranked),
            "member_ids": member_ids,
            "items": [_public_member_item(item) for item in ranked],
            "debug_bundles": {
                "grouped_by": "group_id",
                "group_id": group_id,
                "member_ids": member_ids,
                "member_names": names,
                # Mirrors `resolve_story_question`'s `source`: a cluster folding
                # with no stateable question is visible in ops rather than
                # having to be inferred from a missing heading.
                "question_source": "venue_parent" if question else "none",
            },
        },
        "_sort_time": sort_time,
    }


def assemble_awards_theme_bundles(
    items: list[dict[str, Any]],
    *,
    min_items: int = 2,
    max_items_per_bundle: int = 8,
) -> list[dict[str, Any]]:
    """Fold complete entertainment award/competition group_id clusters into one
    expandable theme bundle; refuse fields beyond its display capacity.

    Mirrors :func:`assemble_geopolitics_theme_bundles` but keys on ``group_id``
    (reconstructed from the dedupe-preserved ``_grouped_members``) and is scoped
    to entertainment award/competition futures. Orthogonal to the geopolitics
    bundler (that keys on ``story_key``); a market belongs to at most one.
    """
    bundle_by_group: dict[str, dict[str, Any]] = {}
    survivor_ids: set[str] = set()
    for item in items:
        members = _award_members_for(item)
        if members is None:
            continue
        members = _sanitize_bundle_members(members)
        if len(members) < min_items:
            continue
        group_id = str(_futures_data(item).get("group_id"))
        if len(members) > max_items_per_bundle:
            logger.info(
                "discover_bundle: awards field exceeds display capacity; refusing partial bundle",
                extra={
                    "group_id": group_id,
                    "member_count": len(members),
                    "capacity": max_items_per_bundle,
                },
            )
            continue
        repaired_awards, narrowed_award_hit = repair_lopsided_group(
            members,
            fallback_pool=(),
            traits=ALL_CALL_217_TRAITS,
            min_members=max(2, min_items),
            target_count=len(members),
            id_fn=_item_id,
        )
        if repaired_awards is None or len(repaired_awards) < min_items:
            continue
        bundle_by_group[group_id] = _apply_call_217_narrowed_bundle_copy(
            _make_awards_bundle_item(group_id, repaired_awards),
            narrowed_award_hit,
        )
        survivor_ids.add(_item_id(item))

    if not bundle_by_group:
        return items

    output: list[dict[str, Any]] = []
    for item in items:
        if _item_id(item) not in survivor_ids:
            output.append(item)
            continue
        group_id = str(_futures_data(item).get("group_id"))
        output.append(bundle_by_group[group_id])

    return output


# ── Theme bundles (movement-led cumulative deadline families — #9878 / #11040) ──


def _make_deadline_family_bundle_item(
    family_payload: dict[str, Any],
    members: list[dict[str, Any]],
    all_group_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    members = _sanitize_bundle_members(members)
    member_by_id = {
        int(_futures_data(item).get("id")): item
        for item in members
        if _futures_data(item).get("id") is not None
    }
    ascending_contracts = family_payload.get("members") or []
    verified_total = family_payload.get("verified_family_count")
    provider_total = family_payload.get("provider_market_count")
    ascending_items: list[dict[str, Any]] = []
    for m in ascending_contracts:
        mid = int(m["market_id"])
        if mid not in member_by_id:
            continue
        raw_item = member_by_id[mid]
        raw_data = dict(_futures_data(raw_item))
        updated_member = dict(m)
        if verified_total is not None:
            updated_member["verified_family_count"] = int(verified_total)
        if provider_total is not None:
            updated_member["provider_market_count"] = int(provider_total)
        raw_data["deadline_member"] = updated_member
        ascending_items.append({**raw_item, "data": raw_data})
    score_pool = all_group_items or ascending_items
    score = max(float(item.get("score") or 0) for item in score_pool)
    rank_score = max(
        float(item.get("_rank_score", item.get("score") or 0))
        for item in score_pool
    )
    sort_time = max(float(item.get("_sort_time") or 0) for item in score_pool)
    member_ids = [int(m["market_id"]) for m in ascending_contracts]
    story_key = str(family_payload["story_key"])
    group_id = str(family_payload["group_id"])
    title = str(family_payload["title"])
    shared_question = str(family_payload["shared_question"])

    return {
        "type": "bundle",
        "score": score,
        "_rank_score": rank_score,
        "reason": shared_question,
        "headline": title,
        "data": {
            "id": f"theme:{story_key}:{'-'.join(str(m) for m in member_ids)}",
            "title": title,
            "kind": "theme",
            "story_key": story_key,
            "group_id": group_id,
            "shared_question": shared_question,
            "item_count": len(ascending_items),
            "member_ids": member_ids,
            "items": [_public_member_item(item) for item in ascending_items],
            "deadline_family": family_payload,
            "debug_bundles": {
                "grouped_by": "deadline_family",
                "story_key": story_key,
                "group_id": group_id,
                "member_ids": member_ids,
                "representative_market_id": family_payload["representative_market_id"],
                "representative_outcome_id": family_payload["representative_outcome_id"],
                "selection_reason": family_payload["selection_reason"],
                "question_source": "deadline_stem",
            },
        },
        "_sort_time": sort_time,
    }


def _expand_refused_single_ladder_item(item: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Split a refused single-market date ladder into plain per-leg markets (#11942)."""
    data = _futures_data(item)
    discover_card = data.get("discover_card")
    if not isinstance(discover_card, Mapping) or not discover_card.get(
        "ladder_treatment_refused"
    ):
        return None
    top_outcomes = data.get("top_outcomes") or []
    if not isinstance(top_outcomes, list) or not _outcomes_are_all_date_buckets(
        top_outcomes
    ):
        return None
    leg_ages = item.get("_refused_ladder_leg_ages") or {}
    base_name = str(data.get("name") or "").rstrip("? ").strip()
    legs: list[dict[str, Any]] = []
    for idx, outcome in enumerate(top_outcomes):
        if not isinstance(outcome, Mapping):
            continue
        label = str(outcome.get("name") or "").strip()
        prob = outcome.get("probability")
        if not label or prob is None:
            continue
        pct = outcome.get("rendered_percent")
        if pct is None:
            pct = round(float(prob) * 100)
        leg_data = dict(data)
        leg_data["name"] = f"{base_name} by {label}?" if base_name else label
        leg_data["leg_key"] = label
        leg_data["top_outcomes"] = [dict(outcome, rank=1)]
        leg_data["outcome_count"] = 1
        leg_data["price_observed_at"] = (
            leg_ages.get(label)
            if isinstance(leg_ages, Mapping) and leg_ages.get(label)
            else data.get("price_observed_at")
        )
        leg_card = dict(discover_card)
        leg_card["suggested_format"] = "binary_probability"
        leg_card["threshold_points"] = []
        leg_card["distribution_outcomes"] = []
        leg_card["distribution_order"] = "probability"
        leg_card["remaining_outcome_count"] = 0
        leg_card["ladder_treatment_refused"] = True
        leg_data["discover_card"] = leg_card
        leg_item = dict(item)
        leg_item.pop("_grouped_members", None)
        leg_item["data"] = leg_data
        leg_item["headline"] = f"{label} at {int(pct)}%"
        leg_item["_ladder_refused"] = True
        if idx == 0:
            leg_item["_ladder_refused_group_head"] = True
        legs.append(leg_item)
    return legs if legs else None


def assemble_deadline_family_bundles(
    items: list[dict[str, Any]],
    *,
    min_items: int = 2,
    max_items_per_bundle: int = 8,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Fold verified single-provider cumulative deadline families into one card (#9878 / #11040).

    Reconstructs candidate families from top-level items and any same-group
    siblings stashed under ``_grouped_members`` by ``_dedupe_futures_by_group_id``.
    Groups that fail cumulative deadline verification (awards races, exclusive
    date buckets, mixed predicates, missing rule-equivalence proof, missing
    outcome/condition IDs, or ambiguous deadlines) pass through untouched.
    """
    candidates_by_group: dict[tuple[str, str], list[dict[str, Any]]] = {}
    seen_ids_by_group: dict[tuple[str, str], set[str]] = {}

    for item in items:
        if item.get("type") != "futures":
            continue
        data = _futures_data(item)
        source = str(data.get("source") or "").strip().lower()
        group_id = str(data.get("group_id") or "").strip()
        if not source or not group_id:
            continue
        key = (source, group_id)
        pool = [item, *_grouped_members(item)]
        bucket = candidates_by_group.setdefault(key, [])
        seen = seen_ids_by_group.setdefault(key, set())
        for candidate in pool:
            if candidate.get("type") != "futures":
                continue
            cid = _item_id(candidate)
            if not cid or cid in seen:
                continue
            seen.add(cid)
            bucket.append(candidate)

    bundle_by_group: dict[tuple[str, str], dict[str, Any]] = {}
    refused_ladder_groups: set[tuple[str, str]] = set()
    represented_ids: set[str] = set()
    lead_item_id_by_group: dict[tuple[str, str], str] = {}

    for key, members in candidates_by_group.items():
        child_members = _sanitize_bundle_members(
            [
                m
                for m in members
                if str(_futures_data(m).get("group_type") or "").strip().lower()
                != "polymarket_event"
            ]
        )
        if len(child_members) >= min_items and any(
            (_futures_data(m).get("discover_card") or {}).get(
                "ladder_treatment_refused"
            )
            for m in members
        ):
            refused_ladder_groups.add(key)
            continue
        if len(child_members) < min_items:
            continue
        contracts: list[dict[str, Any]] = []
        for member in child_members:
            contract = _futures_data(member).get("deadline_member")
            if not isinstance(contract, dict):
                contracts = []
                break
            contracts.append(contract)
        if len(contracts) < min_items:
            continue

        full_family, err = verify_and_select_deadline_family(contracts, now=now)
        if full_family is None or err is not None:
            if err == "ladder_refused":
                refused_ladder_groups.add(key)
            continue

        chosen_members = child_members
        family_payload = full_family
        if len(child_members) > max_items_per_bundle:
            rep_id = int(full_family["representative_market_id"])
            ranked = sorted(
                child_members,
                key=lambda it: (
                    0 if int(_futures_data(it).get("id") or -1) == rep_id else 1,
                    -float(it.get("score") or 0),
                ),
            )[:max_items_per_bundle]
            chosen_contracts = []
            total_known = max(
                int(full_family.get("provider_market_count") or 0),
                len(child_members),
            )
            verified_total = int(
                full_family.get("verified_family_count")
                or len(full_family.get("members") or child_members)
            )
            for m in ranked:
                c = dict(_futures_data(m)["deadline_member"])
                c["provider_market_count"] = total_known
                c["verified_family_count"] = verified_total
                chosen_contracts.append(c)
            capped_family, capped_err = verify_and_select_deadline_family(
                chosen_contracts, now=now
            )
            if capped_family is None or capped_err is not None:
                if capped_err == "ladder_refused":
                    refused_ladder_groups.add(key)
                continue
            chosen_members = ranked
            family_payload = capped_family

        repaired_deadline, narrowed_deadline_hit = repair_lopsided_group(
            chosen_members,
            fallback_pool=(),
            traits=ALL_CALL_217_TRAITS,
            min_members=max(2, min_items),
            target_count=len(chosen_members),
            id_fn=_item_id,
        )
        if repaired_deadline is None or len(repaired_deadline) < min_items:
            continue
        bundle_by_group[key] = _apply_call_217_narrowed_bundle_copy(
            _make_deadline_family_bundle_item(
                family_payload, repaired_deadline, all_group_items=members
            ),
            narrowed_deadline_hit,
        )
        for m in members:
            represented_ids.add(_item_id(m))

    cleaned_items: list[dict[str, Any]] = []
    for item in items:
        if item.get("type") != "futures":
            cleaned_items.append(item)
            continue
        data = _futures_data(item)
        key = (
            str(data.get("source") or "").strip().lower(),
            str(data.get("group_id") or "").strip(),
        )
        if key in bundle_by_group:
            cleaned_items.append(item)
            continue
        siblings = [
            sib
            for sib in _grouped_members(item)
            if not sib.get("_q8_family_only_admission")
        ]
        if key in refused_ladder_groups:
            plain_legs = [
                m
                for m in [item, *siblings]
                if not m.get("_q8_family_only_admission")
                and str(_futures_data(m).get("group_type") or "").strip().lower()
                != "polymarket_event"
            ]
            for idx, leg in enumerate(plain_legs):
                plain_leg = dict(leg)
                plain_leg.pop("_grouped_members", None)
                plain_leg["_ladder_refused"] = True
                if idx == 0:
                    plain_leg["_ladder_refused_group_head"] = True
                cleaned_items.append(plain_leg)
            continue
        expanded_single = _expand_refused_single_ladder_item(item)
        if expanded_single is not None:
            cleaned_items.extend(expanded_single)
            continue
        if item.get("_q8_family_only_admission"):
            if siblings:
                promoted = dict(siblings[0])
                if len(siblings) > 1:
                    promoted["_grouped_members"] = list(siblings[1:])
                else:
                    promoted.pop("_grouped_members", None)
                cleaned_items.append(promoted)
            continue
        if "_grouped_members" in item:
            updated_item = dict(item)
            if siblings:
                updated_item["_grouped_members"] = siblings
            else:
                updated_item.pop("_grouped_members", None)
            cleaned_items.append(updated_item)
        else:
            cleaned_items.append(item)
    items = cleaned_items

    if not bundle_by_group:
        return items

    for item in items:
        if item.get("type") != "futures":
            continue
        data = _futures_data(item)
        key = (
            str(data.get("source") or "").strip().lower(),
            str(data.get("group_id") or "").strip(),
        )
        if key in bundle_by_group and key not in lead_item_id_by_group:
            lead_item_id_by_group[key] = _item_id(item)

    emitted_groups: set[tuple[str, str]] = set()
    output: list[dict[str, Any]] = []
    for item in items:
        iid = _item_id(item)
        if item.get("type") == "futures":
            data = _futures_data(item)
            key = (
                str(data.get("source") or "").strip().lower(),
                str(data.get("group_id") or "").strip(),
            )
            if key in bundle_by_group:
                if key not in emitted_groups and iid == lead_item_id_by_group.get(key):
                    output.append(bundle_by_group[key])
                    emitted_groups.add(key)
                continue
        if iid in represented_ids:
            continue
        output.append(item)

    return output


# ── Theme bundles (today's biggest swings — Phase 1, slice 6) ──────────────────
#
# Cap-and-FOLD the feed's biggest GUARDED 24h movers into ONE expandable
# ``type:bundle`` ``kind="theme"`` "Today's biggest swings" card, instead of
# scattering N high-movement cards. Folds items ALREADY in ``feed_items`` (the
# per-outcome ``probability_change_24h`` is in-feed at feed.py:1948-1962) — NO
# new DB pool. Discover-mode only, like slices 1/3.
#
# GUARD (Alex design round 2 — a naive biggest-mover is net-negative): exclude
# resolved/settled markets, exclude probability-extreme / settlement-jump end
# states (a leader sitting at ~100% is a settlement, not a live story), and
# require a sustained move above a threshold. Scoped to FUTURES items (where the
# swing stories live; ``_futures_data`` returns {} for non-futures, so events
# are naturally excluded and the ThemeBundleCard's futures members render
# cleanly). Gotcha #23: un-normalized candidate binaries that sum >100% can show
# a spurious near-100% leader — the extreme-prob guard excludes those too.

SWINGS_THEME_LABEL = "Today's biggest swings"
SWINGS_MIN_SWING = 0.15  # sustained 24h move ≥ 15pp to count as a "swing"
SWINGS_EXTREME = 0.95    # leader at/above this = near-settled/settlement-jump → exclude
_SWINGS_RESOLVED_STATUSES = {"resolved", "closed", "settled", "finalized"}


def _swing_magnitude(
    item: dict[str, Any], *, min_swing: float, extreme: float
) -> float | None:
    """Guarded swing magnitude (max |24h change|) for a FUTURES feed item, or
    None if it fails the guard (non-futures / resolved / extreme / no real move).
    """
    data = _futures_data(item)
    if not data:
        return None
    # GUARD: never surface a resolved/settled market as a "swing".
    if str(data.get("status") or "").strip().lower() in _SWINGS_RESOLVED_STATUSES:
        return None
    outcomes = data.get("top_outcomes")
    if not isinstance(outcomes, list) or not outcomes:
        return None
    probs = [
        float(o["probability"])
        for o in outcomes
        if isinstance(o, dict) and o.get("probability") is not None
    ]
    # GUARD: exclude probability-extreme / near-settled (settlement jump, not a
    # live story) — also catches un-normalized candidate-binary leaders (#23).
    if probs and max(probs) >= extreme:
        return None
    changes = [
        abs(float(o["probability_change_24h"]))
        for o in outcomes
        if isinstance(o, dict) and o.get("probability_change_24h") is not None
    ]
    if not changes:
        return None
    mag = max(changes)
    return mag if mag >= min_swing else None


def _make_swings_bundle_item(scored: list[tuple[float, dict[str, Any]]]) -> dict[str, Any]:
    # Members ranked by swing magnitude (biggest mover leads the mini-ranked-peek).
    sanitized_items = _sanitize_bundle_members([it for _, it in scored])
    kept_item_keys = {id(it) for it in sanitized_items}
    ranked = [it for _, it in scored if id(it) in kept_item_keys]
    scored = [(mag, it) for mag, it in scored if id(it) in kept_item_keys]
    score = max(float(it.get("score") or 0) for it in ranked)
    sort_time = max(float(it.get("_sort_time") or 0) for it in ranked)
    member_ids = [_futures_data(it).get("id") for it in ranked]
    names = [str(_futures_data(it).get("name") or "") for it in ranked]
    return {
        "type": "bundle",
        "score": score,
        # D1 clause c (#4066): this one already named a signal rather than
        # inventory — the members share "what moved most today", which IS the
        # question. Phrased as one.
        "reason": "What moved most today?",
        "headline": SWINGS_THEME_LABEL,
        "data": {
            "id": f"theme:swings:{'-'.join(str(m) for m in member_ids)}",
            "title": SWINGS_THEME_LABEL,
            "kind": "theme",
            "shared_question": "What moved most today?",
            "story_key": "swings",
            "item_count": len(ranked),
            "member_ids": member_ids,
            "items": [_public_member_item(it) for it in ranked],
            "debug_bundles": {
                "grouped_by": "swing_magnitude",
                "member_ids": member_ids,
                "member_names": names,
                "swings_pp": [round(mag * 100, 1) for mag, _ in scored],
            },
        },
        "_sort_time": sort_time,
    }


def assemble_swings_theme_bundles(
    items: list[dict[str, Any]],
    *,
    min_items: int = 2,
    max_items_per_bundle: int = 6,
    min_swing: float = SWINGS_MIN_SWING,
    extreme: float = SWINGS_EXTREME,
) -> list[dict[str, Any]]:
    """Fold the biggest GUARDED 24h movers into ONE "Today's biggest swings"
    bundle (Discover-mode only). Fewer than ``min_items`` qualifiers → untouched.
    """
    raw_scored: list[tuple[float, dict[str, Any]]] = []
    for item in items:
        mag = _swing_magnitude(item, min_swing=min_swing, extreme=extreme)
        if mag is not None:
            raw_scored.append((mag, item))
    raw_scored.sort(key=lambda x: x[0], reverse=True)
    sanitized_swing_items = _sanitize_bundle_members([it for _, it in raw_scored])
    allowed_swing_obj_ids = {id(it) for it in sanitized_swing_items}
    scored = [(mag, it) for mag, it in raw_scored if id(it) in allowed_swing_obj_ids]
    if len(scored) < min_items:
        return items
    initial_items = [it for _, it in scored[:max_items_per_bundle]]
    fallback_items = [it for _, it in scored[max_items_per_bundle:]]
    score_by_obj = {id(it): mag for mag, it in scored}
    repaired_swing_items, narrowed_swing_hit = repair_lopsided_group(
        initial_items,
        fallback_pool=fallback_items,
        traits=ALL_CALL_217_TRAITS,
        min_members=max(2, min_items),
        target_count=min(len(scored), max_items_per_bundle),
        id_fn=_item_id,
    )
    if repaired_swing_items is None or len(repaired_swing_items) < min_items:
        return items
    chosen = [(score_by_obj[id(it)], it) for it in repaired_swing_items]
    chosen_ids = {_item_id(it) for _, it in chosen}
    bundle = _apply_call_217_narrowed_bundle_copy(
        _make_swings_bundle_item(chosen), narrowed_swing_hit
    )

    output: list[dict[str, Any]] = []
    emitted = False
    for item in items:
        if _item_id(item) in chosen_ids:
            if not emitted:
                output.append(bundle)
                emitted = True
            continue
        output.append(item)
    return output


# ── Round-up: "NFL division front-runners" (#10354 producer, #10357 card) ─────

#: Alex, 2026-10-06 (Fable R4): the footer wording, accepted for now. "of 8" is
#: always true when the card exists, because the card exists only when all
#: eight registered divisions blend.
NFL_DIVISION_ROUNDUP_TITLE = "NFL division front-runners"
NFL_DIVISION_ROUNDUP_FOOTER = "The 4 closest of 8 divisions"
NFL_DIVISION_ROUNDUP_ROWS = 4
NFL_DIVISION_ROUNDUP_ID = "roundup:nfl-division-front-runners"
NFL_DIVISION_ROUNDUP_SLUG = "roundup-nfl-division-front-runners"
NFL_DIVISION_ROUNDUP_HREF = container_public_href(NFL_DIVISION_ROUNDUP_SLUG)
NFL_DIVISION_ROUNDUP_COLLECTION_REF: dict[str, str] = {
    "slug": NFL_DIVISION_ROUNDUP_SLUG,
    "href": NFL_DIVISION_ROUNDUP_HREF,
    "name": NFL_DIVISION_ROUNDUP_TITLE,
}
NFL_DIVISION_ROUNDUP_SECTION_TITLE = "The 4 closest races"
NFL_DIVISION_ROUNDUP_CACHE_TTL_S = 60.0


def nfl_division_roundup_enabled() -> bool:
    """One setting turns the round-up card and its container on or off together."""
    import os

    return os.getenv("NFL_DIVISION_ROUNDUP_ENABLED", "true").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def nfl_division_roundup_revision(member_ids: Sequence[int]) -> int:
    """Stable positive integer from the ordered member ids (CRC32 of comma-joined ids)."""
    from app.utils.roundup_containers import roundup_revision

    return roundup_revision(member_ids)


def reset_nfl_division_roundup_cache_for_tests() -> None:
    from app.utils.roundup_containers import reset_roundup_cache_for_tests

    reset_roundup_cache_for_tests()


def _nfl_club_source_mark(club: Any) -> dict[str, Any]:
    """Explain the held blend; the register's row-touch age is not a read witness."""
    from app.utils.futures_source_mark import verified_futures_source_mark

    return verified_futures_source_mark(
        (
            ("kalshi", club.kalshi_probability),
            ("polymarket", club.polymarket_probability),
        ),
        club.probability,
        club.rule,
    )


def assemble_nfl_division_roundup(
    blends: list[Any],
    refusals: list[Any],
    *,
    collection_ref: Optional[dict[str, Any]] = None,
    score: float = 0.0,
) -> Optional[dict[str, Any]]:
    """The round-up feed item, or None.

    MEMBERSHIP (Alex's rulings, R4 "Rulings so far"; selection per #10354):
    every one of the eight registered divisions must have a verified blend from
    both venues (`nfl_division_register.compose_register`). One refusal and
    there is no card; the refusal is a matching defect for the caller to
    report, never a card state. Then the four divisions with the LOWEST leader
    probability are chosen (the closest races; a tie keeps register order) and
    listed HIGHEST first.

    Every number is the blend `compose_register` produced; nothing here blends,
    rounds or re-weights. A row is as old as its leader's oldest contributing
    price. `collection_ref` is the container this card opens; without one the
    web card refuses to draw (it must open what it shows), so a missing ref is
    passed through as None rather than invented.
    """
    from app.utils.nfl_division_register import NFL_DIVISION_REGISTER

    if refusals or len(blends) != len(NFL_DIVISION_REGISTER):
        return None
    order = {p.division: i for i, p in enumerate(NFL_DIVISION_REGISTER)}
    if {b.division for b in blends} != set(order):
        return None

    closest = sorted(blends, key=lambda b: (b.leader.probability, order[b.division]))[:NFL_DIVISION_ROUNDUP_ROWS]
    shown = sorted(closest, key=lambda b: (-b.leader.probability, order[b.division]))

    from app.utils.feed_reasons import format_tied_leaders

    rows = []
    for b in shown:
        lead = b.leader
        tied = getattr(b, "leaders", (lead,))
        club_label = format_tied_leaders([c.club for c in tied])
        stamps = [c.observed_at for c in tied]
        row_observed_at = (
            min(stamps).isoformat()
            if stamps and all(s is not None for s in stamps)
            else None
        )
        source_mark = _nfl_club_source_mark(lead)
        if len(tied) > 1:
            # A printed-percent tie can join different exact numbers and inputs.
            # The unchanged row number is the leader's; say whose inputs it uses.
            source_mark["method"] += f" · Inputs for {lead.club}"
        rows.append({
            "market_id": int(b.kalshi_market_id),
            "label": f"{b.division}: {club_label}",
            "probability": float(lead.probability),
            "source_mark": source_mark,
            "observed_at": row_observed_at,
            "pair": {"kalshi_market_id": int(b.kalshi_market_id), "polymarket_market_id": int(b.polymarket_market_id)},
        })
    member_ids = [r["market_id"] for r in rows]
    return {
        "type": "bundle",
        "score": float(score),
        "reason": NFL_DIVISION_ROUNDUP_TITLE,
        "headline": NFL_DIVISION_ROUNDUP_TITLE,
        "context_summary": None,
        "data": {
            "id": NFL_DIVISION_ROUNDUP_ID,
            "title": NFL_DIVISION_ROUNDUP_TITLE,
            "kind": "roundup",
            "story_key": NFL_DIVISION_ROUNDUP_ID,
            "shared_question": None,
            "item_count": len(rows),
            "member_ids": member_ids,
            "items": [],
            "collection_ref": collection_ref,
            "roundup": {
                "kicker": "Round-up",
                "tag": "NFL",
                "footer": NFL_DIVISION_ROUNDUP_FOOTER,
                "rows": rows,
            },
        },
    }


def _format_kalshi_roundup_base_card(
    market_or_row: Any,
    withheld_ids: Optional[set[int]] = None,
) -> dict[str, Any]:
    """Build search's futures card (`_format_futures_for_search`) for a Kalshi division row."""
    from datetime import datetime
    from types import SimpleNamespace

    from app.routes.events import _format_futures_for_search

    if isinstance(market_or_row, Mapping):
        def _dt(v: Any) -> Optional[datetime]:
            if isinstance(v, datetime):
                return v
            if isinstance(v, str) and v.strip():
                try:
                    return datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
                except ValueError:
                    return None
            return None

        outcomes = [
            SimpleNamespace(
                id=idx + 1,
                external_id=str(o.get("name") or ""),
                name=str(o.get("name") or ""),
                current_probability=(
                    float(o["probability"]) if o.get("probability") is not None else None
                ),
                current_american_odds=None,
                current_yes_bid=None,
                current_yes_ask=None,
                probability_change_24h=None,
                rank=idx + 1,
                last_updated=_dt(o.get("last_updated") or o.get("observed_at")),
                is_winner=False,
                resolution_source=None,
                volume=None,
            )
            for idx, o in enumerate(market_or_row.get("outcomes") or ())
        ]
        market_obj = SimpleNamespace(
            id=int(market_or_row["market_id"]),
            name=str(market_or_row.get("name") or ""),
            sport=SimpleNamespace(key="americanfootball_nfl", name="NFL"),
            category="sports",
            llm_sport_category="nfl",
            market_tier=4,
            market_type="field",
            status=str(market_or_row.get("status") or "open"),
            source=str(market_or_row.get("source") or "kalshi"),
            resolution_date=_dt(market_or_row.get("resolution_date")),
            updated_at=None,
            outcomes=outcomes,
        )
        return _format_futures_for_search(market_obj, withheld_ids)  # type: ignore[arg-type]
    return _format_futures_for_search(market_or_row, withheld_ids)


def _build_nfl_division_roundup_members(
    blends: list[Any],
    refusals: list[Any],
    kalshi_cards: Mapping[int, dict[str, Any]],
    *,
    score: float = 0.0,
) -> tuple[Optional[dict[str, Any]], Optional[list[dict[str, Any]]]]:
    """Build the NFL round-up feed item and ordered container member entries from one decision."""
    from app.utils.container_presentation import MEMBER_MARKET, market_destination

    feed_item = assemble_nfl_division_roundup(
        blends,
        refusals,
        collection_ref=dict(NFL_DIVISION_ROUNDUP_COLLECTION_REF),
        score=score,
    )
    if feed_item is None:
        return None, None

    rows = feed_item["data"]["roundup"]["rows"]
    if len(rows) != NFL_DIVISION_ROUNDUP_ROWS:
        return None, None

    by_kalshi_id = {int(b.kalshi_market_id): b for b in blends}
    members: list[dict[str, Any]] = []
    for row in rows:
        mid = int(row["market_id"])
        div_blend = by_kalshi_id.get(mid)
        base_card = kalshi_cards.get(mid)
        if div_blend is None or not isinstance(base_card, dict) or base_card.get("_withheld_reason"):
            return None, None
        blended_outcomes = [
            {
                "name": c.club,
                "probability": float(c.probability),
                "source_mark": _nfl_club_source_mark(c),
            }
            for c in sorted(div_blend.clubs, key=lambda c: -c.probability)
        ]
        if len(blended_outcomes) != 4:
            return None, None
        tied = getattr(div_blend, "leaders", (div_blend.leader,))
        stamps = [c.observed_at for c in tied]
        lead_age = (
            min(stamps).isoformat()
            if stamps and all(s is not None for s in stamps)
            else None
        )
        card = {
            **base_card,
            "top_outcomes": blended_outcomes,
            "outcome_count": 4,
            "sources": ["kalshi", "polymarket"],
            "source": "both",
            "source_count": 2,
            "prices_updated_at": lead_age,
        }
        members.append(
            {
                "type": MEMBER_MARKET,
                "id": mid,
                "destination": market_destination(mid),
                "card": card,
                "event_id": None,
            }
        )
    from app.utils.roundup_containers import RoundupMembers, compose_roundup_feed_item

    enriched_feed_item = compose_roundup_feed_item(
        NFL_DIVISION_ROUNDUP_PRODUCER,
        RoundupMembers(members=members, rows=rows, feed_item=feed_item),
    )
    return enriched_feed_item, members


def compose_nfl_division_roundup(
    blends: list[Any],
    refusals: list[Any],
    kalshi_cards: Mapping[int, dict[str, Any]],
    *,
    score: float = 0.0,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """Pure composer returning ``(feed_item, container_payload)`` via the generic composer."""
    from app.utils.roundup_containers import compose_roundup_container

    feed_item, members = _build_nfl_division_roundup_members(
        blends, refusals, kalshi_cards, score=score
    )
    if feed_item is None or members is None:
        return None, None
    return feed_item, compose_roundup_container(NFL_DIVISION_ROUNDUP_PRODUCER, members)


async def produce_nfl_division_roundup(db: Any) -> Any:
    """Produce ``RoundupMembers`` or ``RoundupRefusal`` for the NFL division front-runners round-up."""
    import logging

    from app.utils.kalshi_display_names import repair_outcome_name_by_ticker
    from app.utils.nfl_division_register import (
        NFL_DIVISION_REGISTER,
        VenueBoard,
        VenueOutcome,
        board_from_row,
        compose_register,
        register_identities,
    )
    from app.utils.roundup_containers import RoundupMembers, RoundupRefusal

    log = logging.getLogger(__name__)

    if isinstance(db, (list, tuple)):
        boards = [
            r if isinstance(r, VenueBoard) else board_from_row(r)
            for r in db
        ]
        blends, refusals = compose_register(boards)
        if refusals or len(blends) != len(NFL_DIVISION_REGISTER):
            log.warning(
                "flow_sentinel matching_defect: nfl_division_roundup refused divisions=%s",
                [(r.division, r.reason) for r in refusals],
            )
            return RoundupRefusal(
                tuple((r.division, r.reason) for r in refusals)
                or (("register", "incomplete_blends"),)
            )
        kalshi_cards: dict[int, dict[str, Any]] = {}
        for r in db:
            if isinstance(r, Mapping) and str(r.get("source") or "").lower() == "kalshi":
                mid = int(r["market_id"])
                kalshi_cards[mid] = _format_kalshi_roundup_base_card(r)
        feed_item, members = _build_nfl_division_roundup_members(
            blends, refusals, kalshi_cards
        )
        if feed_item is None or members is None:
            return RoundupRefusal((("register", "card_serialization_failed"),))
        return RoundupMembers(
            members=members,
            rows=feed_item["data"]["roundup"]["rows"],
            feed_item=feed_item,
        )

    from sqlalchemy import and_, or_, select
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import selectinload

    from app.models import FuturesMarket
    from app.routes.futures import withheld_price_outcome_ids_for_markets
    from app.utils.futures_price_screen import project_dated_trade_market

    identities = register_identities()
    clauses = [
        and_(FuturesMarket.source == src, FuturesMarket.external_id == ext)
        for src, ext in identities
    ]
    markets = list(
        (
            await db.execute(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.sport), selectinload(FuturesMarket.outcomes))
                .where(or_(*clauses))
            )
        )
        .scalars()
        .all()
    )

    boards = []
    by_id: dict[int, Any] = {}
    for m in markets:
        if isinstance(m, Mapping):
            boards.append(board_from_row(m))
            by_id[int(m["market_id"])] = m
        else:
            mid = int(m.id)
            by_id[mid] = m
            boards.append(
                VenueBoard(
                    market_id=mid,
                    source=str(m.source or ""),
                    external_id=str(m.external_id or ""),
                    status=m.status,
                    mutually_exclusive=m.mutually_exclusive,
                    resolution_date=m.resolution_date,
                    outcomes=tuple(
                        VenueOutcome(
                            name=(
                                repair_outcome_name_by_ticker(
                                    getattr(o, "external_id", None),
                                    getattr(o, "name", None),
                                )
                                or str(o.name or "")
                            ),
                            probability=(
                                float(o.current_probability)
                                if getattr(o, "current_probability", None) is not None
                                else (
                                    float(o.probability)
                                    if getattr(o, "probability", None) is not None
                                    else None
                                )
                            ),
                            observed_at=getattr(o, "last_updated", None)
                            or getattr(o, "observed_at", None),
                        )
                        for o in (m.outcomes or ())
                    ),
                )
            )

    blends, refusals = compose_register(boards)
    if refusals or len(blends) != len(NFL_DIVISION_REGISTER):
        return RoundupRefusal(
            tuple((r.division, r.reason) for r in refusals)
            or (("register", "incomplete_blends"),)
        )

    orm_kalshi = [
        by_id[int(b.kalshi_market_id)]
        for b in blends
        if int(b.kalshi_market_id) in by_id and not isinstance(by_id[int(b.kalshi_market_id)], Mapping)
    ]
    withheld: dict[int, set[int]] = {}
    if orm_kalshi and isinstance(db, AsyncSession):
        withheld = await withheld_price_outcome_ids_for_markets(db, orm_kalshi)

    kalshi_cards = {}
    for b in blends:
        k_id = int(b.kalshi_market_id)
        m_row = by_id.get(k_id)
        if m_row is None:
            return RoundupRefusal(((b.division, "kalshi_row_missing"),))
        w_ids = withheld.get(k_id)
        if w_ids and not isinstance(m_row, Mapping):
            pair = next((p for p in NFL_DIVISION_REGISTER if p.division == b.division), None)
            reg_names = {c.kalshi_outcome for c in pair.clubs} if pair else set()
            if any(
                getattr(o, "id", None) in w_ids
                and (
                    repair_outcome_name_by_ticker(
                        getattr(o, "external_id", None),
                        getattr(o, "name", None),
                    )
                    or getattr(o, "name", None)
                )
                in reg_names
                for o in (getattr(m_row, "outcomes", None) or ())
            ):
                log.warning(
                    "flow_sentinel matching_defect: nfl_division_roundup withheld kalshi price division=%s",
                    b.division,
                )
                return RoundupRefusal(((b.division, "withheld_kalshi_price"),))
        try:
            if not isinstance(m_row, Mapping):
                m_row = project_dated_trade_market(m_row, w_ids)
            kalshi_cards[k_id] = _format_kalshi_roundup_base_card(m_row, w_ids)
        except Exception:  # noqa: BLE001
            log.exception("nfl_division_roundup: kalshi market %s card failed", k_id)
            return RoundupRefusal(((b.division, "kalshi_card_failed"),))

    feed_item, members = _build_nfl_division_roundup_members(
        blends, refusals, kalshi_cards
    )
    if feed_item is None or members is None:
        return RoundupRefusal((("register", "card_serialization_failed"),))
    return RoundupMembers(
        members=members,
        rows=feed_item["data"]["roundup"]["rows"],
        feed_item=feed_item,
    )


def _make_nfl_division_roundup_producer() -> Any:
    from app.utils.roundup_containers import RoundupProducer, register_roundup_producer

    return register_roundup_producer(
        RoundupProducer(
            slug=NFL_DIVISION_ROUNDUP_SLUG,
            name=NFL_DIVISION_ROUNDUP_TITLE,
            kind="roundup",
            category="nfl",
            section_title=NFL_DIVISION_ROUNDUP_SECTION_TITLE,
            footer=NFL_DIVISION_ROUNDUP_FOOTER,
            produce=produce_nfl_division_roundup,
            relations=("same_measure", "same_window"),
            level="member",
            tag="NFL",
            story_key=NFL_DIVISION_ROUNDUP_ID,
            enabled=nfl_division_roundup_enabled,
        )
    )


NFL_DIVISION_ROUNDUP_PRODUCER = _make_nfl_division_roundup_producer()


async def nfl_division_roundup(
    db: Any,
    *,
    score: float = 0.0,
    now: Optional[float] = None,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """One function decides both ``(feed_item, container_payload)`` via the producer registry."""
    from app.utils.roundup_containers import evaluate_roundup_producer

    feed_item, container_payload = await evaluate_roundup_producer(
        NFL_DIVISION_ROUNDUP_PRODUCER, db, now=now
    )
    if feed_item is not None and score:
        feed_item["score"] = float(score)
    return feed_item, container_payload

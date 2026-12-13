"""Pure game-market name and Kalshi ticker classification helpers.

Extracted from ``app.routes.events`` so Celery workers (such as
``venue_poll_30s``) can classify markets without importing FastAPI route modules.
"""

from __future__ import annotations

import re
from typing import Optional

from app.utils.game_market_class import (
    is_game_winner_market,
    is_named_team_ou_market,
    kalshi_series_period,
    names_a_scoped_segment,
)
from app.utils.prop_window import names_a_contest_segment

_PLAYER_PROP_RE = re.compile(
    r"(?:points|assists|rebounds|steals|blocks|three.?pointers?|3.?pointers?|"
    r"turnovers|strikeouts|hits|runs|home.?runs|goals|saves|sacks|"
    r"passing.?yards|rushing.?yards|receiving.?yards|touchdowns|"
    r"PRA|PA|PR|RA|double.?doubles?|triple.?doubles?|first.?basket)\b",
    re.IGNORECASE,
)

# Polymarket names a player prop "<Player>: <Stat> O/U <line>" — the line is on the
# MARKET, and the outcomes are a bare "Over"/"Under". That shape has to be told apart
# from a genuine total that also carries "O/U" ("Cardinals vs. Reds: O/U 10.5") and
# from a team stat total ("Yankees at Red Sox: Total Runs"). A bare stat-word search
# is NOT enough to do it — it matches both of those too (#1976 §5), so the test is
# structural: a non-matchup subject, then a stat word, then the O/U line.
_PLAYER_PROP_OU_RE = re.compile(
    r"^\s*(?P<who>[^:]{2,60}?)\s*:\s*(?P<stat>[^:]*?)\bO/U\b\s*\d+(?:\.\d+)?\s*$",
    re.IGNORECASE,
)
# "Yankees vs Red Sox", "Boston at Atlanta" — a matchup subject means the line belongs
# to the GAME, not to a person.
_MATCHUP_SUBJECT_RE = re.compile(r"\b(?:vs\.?|at)\b", re.IGNORECASE)

# The stat words `_PLAYER_PROP_RE` never learned, and the reason #3594 happened:
# Polymarket's baseball card quotes "<Player>: Total Bases O/U n" and "bases" is in
# neither vocabulary, so the structural test above returned False and the market fell
# through to `game_total`. Measured on production 2026-09-06: `Total Bases` was the
# ONLY missing family (52 open markets across 5 events; every other subject-prefixed
# O/U stat — home runs, hits, strikeouts, hits + runs + rbis — already matched).
#
# Kept SEPARATE from `_PLAYER_PROP_RE` on purpose. That regex is the shared vocabulary
# three other classifier branches consult, and it is asked a looser question there
# ("does this name mention a stat"); this one is only ever asked of a name that has
# already proved the `<non-matchup subject>: <stat> O/U <line>` shape, so a word may be
# safe here and unsafe there. Widening the shared one instead would move markets on
# paths this issue never measured.
#
# `outs` joined the list for #3995: "Sean Manaea: Outs Recorded O/U 16.5" proved the
# shape, matched neither vocabulary, and so classified `game_total` — putting a
# PITCHER'S outs line on the run ladder as a rung at 16.5, five runs past the top of
# the real one. Measured on production 2026-09-08: 21 such markets across 18 events.
# `\bouts\b` cannot match "strikeouts" — the preceding "e" is a word character, so the
# opening `\b` fails — which is why the word is safe to add here even though
# `_PLAYER_PROP_RE` already carries "strikeouts" for the looser question.
#
# The football words joined for #6909. Polymarket's NFL card quotes
# "<Player>: Receptions O/U 3.5", "Passing Completions O/U 21.5", "Passing
# Attempts O/U 35.5" and "Longest Reception O/U 19.5", and none of those stat
# words is in either vocabulary, so all four classified `game_total` — the
# game's combined POINTS. Measured on production 2026-09-28 (NFL, 21 days):
# 446 + 37 + 34 + 25 markets across 30 events, and the only sport any of the
# four words appears in. Two ways that went wrong, both on the same page:
#   * lines inside football's 15–120 band stayed on the points ladder —
#     `Bo Nix: Passing Attempts O/U 35.5` served as a 35.5-point total rung on
#     Broncos–Rams (`/api/events/14780548/game-markets`), and five such rungs on
#     Cowboys–Ravens;
#   * lines below it (every receptions line) were deleted by the range guard
#     before kick-off — Monday night's 18 receptions lines reached no section —
#     and after the final were rescued to `other[]` as a Won/Lost pair with no
#     stat line, though the grader already maps "receptions", "passing
#     completions" and "longest reception" to box-score keys.
# NCAAF's "Utah State Total Receptions: O/U 19.5" is NOT this shape — the stat
# sits in the subject and the part after the colon is empty — so it does not
# move here.
_PLAYER_PROP_OU_STAT_RE = re.compile(
    r"\b(?:bases|rbis?|walks|doubles|triples|singles|outs|"
    r"receptions|completions|attempts|longest\s+(?:reception|rush))\b",
    re.IGNORECASE,
)


def _is_player_prop_ou_market(name: str) -> bool:
    """True for Polymarket's "<Player>: <Stat> O/U <line>" player-prop shape."""
    m = _PLAYER_PROP_OU_RE.match(name or "")
    if not m:
        return False
    if _MATCHUP_SUBJECT_RE.search(m.group("who")):
        return False
    stat = m.group("stat")
    return bool(_PLAYER_PROP_RE.search(stat) or _PLAYER_PROP_OU_STAT_RE.search(stat))


def _is_team_stat_market(name: str) -> bool:
    """Check if this is a team-level stat market (not a player prop).

    Team stat markets have patterns like "Cleveland at LA: Points" where
    the part after the colon is ONLY a stat word. Player props have a
    player name before the stat: "Cleveland at LA: Trae Young Points".
    """
    colon_idx = name.find(":")
    if colon_idx < 0:
        return False
    after_colon = name[colon_idx + 1:].strip()
    # If the text after the colon is JUST a stat word (with optional whitespace),
    # it's a team stat market, not a player prop
    return bool(re.fullmatch(
        r"(?:points|assists|rebounds|steals|blocks|three.?pointers?|3.?pointers?|"
        r"turnovers|strikeouts|hits|runs|home.?runs|goals|saves|sacks|"
        r"passing.?yards|rushing.?yards|receiving.?yards|touchdowns|kills|"
        r"double.?doubles?|triple.?doubles?)",
        after_colon,
        re.IGNORECASE,
    ))


#: A SCORING RACE: which side reaches a score first, or neither (#5133 defect A).
#:
#: Kalshi ships six per NFL game — `KXNFLRACE-26SEP09NESEA-{7,10,14,21,28,35}`,
#: named "New Orleans vs Detroit: Race to 14 Points" — with three team-level
#: outcomes: "Detroit reaches 14 points first", "New Orleans reaches 14 points
#: first", "Neither team reaches 14 points".
#:
#: `_PLAYER_PROP_RE` matches the bare word "Points" and `_is_team_stat_market` is
#: False (the text after the colon is not a LONE stat word), so every one of them
#: classified `player_prop`. Measured on production 2026-09-11, 11 NFL events:
#: 153 of 174 no-colon rows in `player_props[]` were these, and the web card
#: rendered six of them as PLAYERS — stat groups headed "RACE TO 14 POINTS",
#: "RACE TO 10 POINTS", … interleaved with Jahmyr Gibbs's yardage ladder. They
#: reached `props_script` too, so THE SCRIPT printed the prop mark "Detroit
#: reaches 14 points first".
#:
#: A race names no player and can never carry one, in any sport. The pattern is
#: deliberately narrower than "race to": it requires the SCORE unit, so a
#: hypothetical player race ("Race to 5 catches") is not swept up by grammar into
#: a rule measured only on team scoring races. All 94 rows in the table on
#: 2026-09-11 match it, and they are all Kalshi NFL.
_SCORING_RACE_RE = re.compile(r"\brace to\s+\d+(?:\.\d+)?\s+points?\b", re.IGNORECASE)
_EXTRA_INNINGS_RE = re.compile(r"\bextra\s+innings?\b", re.IGNORECASE)


def _is_scoring_race_market(name: str) -> bool:
    """True for "…: Race to 14 Points" — a team market, never a player prop."""
    return bool(_SCORING_RACE_RE.search(name or ""))


def _is_extra_innings_market(name: str) -> bool:
    """True for "…: Extra Innings" — "extRA" ends in RA (`_PLAYER_PROP_RE`),
    but extra innings is a game-level other market, never a player prop."""
    return bool(_EXTRA_INNINGS_RE.search(name or ""))


#: One inning, not a run of them. `\binning\b` matches "2nd Inning Total" and
#: "1st Inning Winner" and CANNOT match "First 5 Innings Total" — the plural's
#: trailing "s" is a word character, so the closing `\b` fails. That is the whole
#: separation between a period market and the half-game aggregates #3951 pins.
_SINGLE_INNING_RE = re.compile(r"\binning\b")

#: Both-teams-to-score, in the two spellings the venues actually publish (#2127):
#: Kalshi suffixes the abbreviation (`"Gijon vs Eldense: BTTS"`), Polymarket
#: writes it out (`"Aruba vs. Antigua and Barbuda: Both Teams to Score"`).
#:
#: `btts` is word-anchored on purpose. Unanchored it is a substring, and the
#: lesson this whole issue is built on — the ticker arm refused in
#: `game_market_class.py` — is that an unanchored `btts` hits the trailing
#: TEAM-CODE PAIR of real game tickers (`KXBSLGAME-26MAR220830MB|BTTS`, a
#: basketball moneyline). The `\b` is what keeps a vocabulary word from
#: matching an identifier fragment. Nothing here reads the ticker at all.
_BTTS_RE = re.compile(r"\bbtts\b|\bboth teams to score\b")

#: A total of the WHOLE game that counts something other than the score (#3995).
#:
#: #3992 was the wrong SCOPE — an inning is a fraction of the contest. This is the
#: other axis: the right scope, the wrong UNIT. Kalshi lists
#: "New York M vs Miami: Total Bases" (`KXMLBTB`) beside "…: Total Runs"
#: (`KXMLBTOTAL`), and "total" with no period marker and no "team" made it a
#: `game_total`. Its five rungs — 2.0, 3.0, 4.0, 5.0, 6.0 — then interleaved with the
#: real ladder's halves on one rail, so the Runs map read
#: `0.5, 1.5, 2.0, 2.5, 3.0, 3.5 … 11.5` and alternated between two quantities every
#: step. Measured on production 2026-09-08: 1,597 events carry it, 1,529 of them
#: beside the `Total Runs` ladder it contaminates.
#:
#: Deliberately NOT the `_NON_MATCH_SCOPE_TOTAL_RES` registry, which is the other
#: shape this could have taken. That filter DELETES the rung from the response, and
#: it is fail-open per event, so it would have fixed only the 1,529 and dropped the
#: market entirely on those. A label moves the rungs instead: they leave the run rail
#: on all 1,597 and land in `other`, which the page already renders. Nothing is
#: deleted anywhere, which is the difference between a classification and a filter.
#:
#: `\bbases\b` is scoped to the totals branch and cannot reach "Total Runs". The
#: player-prop form ("Brandon Marsh: Total Bases O/U 2.5") is already `player_prop`
#: by the check above this one, so ORDER is load-bearing: this must stay below it.
#:
#: `corners` is the soccer half of the same class (#9308). Polymarket lists a corners
#: ladder beside the goals one on nearly every fixture ("O/U 9.5 Total Corners",
#: "1st Half O/U 4.5 Total Corners", "<Club> O/U 5.5 Corners"); Kalshi lists
#: "<A> vs <B>: Total Corners". Measured 2026-09-28 over 60 days of linked totals
#: markets: 26,405 name corners, and 0 name cards, bookings, shots, fouls or offsides.
#: So those words stay OUT until a venue lists them ("Cards" is also a Cardinals
#: nickname). On a 400-market sample, 303 classified `game_total` and 86 `half_total`.
#: Japan–Venezuela (15312535) served "O/U 8.5 Total Corners" as its 8.5-GOALS rung,
#: and León–Juárez's 1st-half goals map read "Four lines quoted" 0.5/3.5/4.5/5.5.
_NON_SCORING_TOTAL_RE = re.compile(r"\b(?:bases|corners?)\b")


def _is_kalshi_game_winner_series(external_id: Optional[str]) -> bool:
    """True for a Kalshi ticker whose SERIES token ends in GAME (`KXMLBGAME-…`).

    The whole series token, never a substring of the ticker: `game` appears
    inside other series names and team codes, which is how a loose ticker read
    goes wrong (see the btts note in `app/utils/game_market_class.py`).
    """
    if not external_id:
        return False
    series = external_id.split("-", 1)[0].upper()
    return series.startswith("KX") and series.endswith("GAME")


def _names_a_match_segment(name: str) -> bool:
    """True if a title scopes itself to a PART of the match (#1529).

    Two shipped readers, either of which is positive evidence on its own:
    `names_a_contest_segment` ("Map 1", "Set #1", "Halftime", "Q1", plus every
    window `prop_window_span` knows) and the shared winner door's ordinal test,
    which also reads the ordinal in FRONT of the word ("2nd Period", "1st Set").
    Neither reads "Game Winner", "Match Winner" or "Round of 16" as a segment.
    """
    return names_a_contest_segment(name) or names_a_scoped_segment(name)


def _classify_game_market(name: str, external_id: Optional[str] = None) -> str:
    """Classify a game-level market name into a type.

    Distinguishes team-level stat markets ("Cleveland at LA: Rebounds")
    from player props ("Trae Young Points") by checking whether the
    stat word is the ENTIRE content after the colon (team stat) vs.
    having a player name before it (player prop).

    Falls back to the Kalshi ticker prefix (``external_id``) when the
    market *name* doesn't contain explicit period markers such as "1st
    Half" or "2H".  Kalshi uses tickers like ``KXNBA2HSPREAD-…`` even
    though the event title is just "Celtics at Warriors".
    """
    lower = name.lower()

    # "1st 5 innings" is the form POLYMARKET emits (measured on Detroit v
    # Minnesota, #3951: "1st 5 Innings O/U 2.5", "1st 5 Innings Spread -1.5").
    # The list carried "first 5 innings" and "f5" and so read Polymarket's
    # half-game lines as full-game ones — a 2.5-run "total" for a 9-inning
    # game. Ordinal-vs-word is the same distinction the list already draws
    # either side of it ("1st half" AND "first half").
    # `first inning`/`1st inning` USED to live here, which made a single inning a
    # "half". It is not one, and only the FIRST inning was ever caught — Kalshi
    # ships one market per inning (`KXMLBINNINGTOTAL-…-2` … `-9`), so innings 2-9
    # wore `game_total` and poured 16 rungs at 0.5 and 1.5 into the pool that
    # prices the projection (#3992). An inning is a PERIOD, and every inning is.
    #
    # Singular `inning` vs plural `innings` is what separates the two families,
    # and it is exact: "2nd Inning Total" is one inning, "First 5 Innings Total"
    # is half the game and must stay `half_total` (#3951 pins it). `\binning\b`
    # cannot match "innings" — the trailing "s" is a word character, so the
    # right-hand `\b` fails.
    _HALF_PATTERNS = ("1st half", "1h", "2nd half", "2h", "first half", "second half",
                      "first 5 innings", "1st 5 innings", "f5 innings", "f5")
    _QUARTER_PATTERNS = ("1st quarter", "2nd quarter", "3rd quarter", "4th quarter",
                         "1q", "2q", "3q", "4q")

    # Head-to-head and 3-ball matchups (golf)
    if any(x in lower for x in ("head-to-head", "h2h", "head to head")):
        return "h2h"
    # "matchup" alone is too generic (used in team vs team contexts),
    # only classify as h2h when combined with golf-specific signals
    if "matchup" in lower and any(x in lower for x in ("golf", "vs.", "vs ")):
        return "h2h"
    if any(x in lower for x in ("3-ball", "3ball", "three-ball", "three ball", "3 ball")):
        return "3ball"

    # A scoring race is decided by its OWN name, before any other branch reads a
    # stat word out of it (#5133 defect A). It sits here rather than beside the
    # player-prop check it currently reaches because the family is a team market
    # whatever else the title says — putting it later would leave the answer
    # resting on "Race to 14 Points" happening to contain no over/under token.
    if _is_scoring_race_market(name):
        return "scoring_race"

    # Both-teams-to-score is decided by its OWN name too, and for the reason the
    # race above spells out — except here the "happening to contain no over/under
    # token" luck has already run out (#2127). A BTTS market is a binary yes/no
    # about BOTH sides scoring; it carries no line and names no player.
    #
    # 🔴 IT MUST SIT ABOVE THE over/under ARM, because that arm is a bare
    # substring test and TEAM NAMES CONTAIN THESE WORDS. Measured 2026-09-22:
    # of 18,680 BTTS rows, 68 carry "under" inside the name — Seattle So*under*s,
    # S*under*land — and reached `game_total`, a market wearing the label of a
    # QUANTITY IT DOES NOT PRICE. The remaining 18,612 fell to `other`. This is
    # the same defect class as the ticker arm refused in `game_market_class.py`:
    # a substring test on a name hits the CLUB, not the market kind.
    if _BTTS_RE.search(lower):
        return "btts"

    # Totals first — "Total Points" is a total, not a player prop
    if "total" in lower or "o/u" in lower:
        # ...but a NAMED PLAYER in front of the line makes it a player prop, which
        # is the exact test the Over/Under branch below already applies. This
        # branch was missing it, and "o/u" is tested here first — so Polymarket's
        # "<Player>: <Stat> O/U <line>" shape never reached the player check and
        # classified as a game total. On a Polymarket-only game that is the WHOLE
        # prop set, and the totals path then reads the line from the OUTCOME name
        # ("Over"/"Under" — no number), so every row dropped and the page served
        # six empty sections over a complete prop set. #1976 §5.
        if _is_player_prop_ou_market(name):
            return "player_prop"
        if "team" in lower:
            return "team_total"
        # Right scope, wrong unit: a whole-game total that counts bases, not runs
        # (#3995). Below the player-prop check on purpose — "<Player>: Total Bases
        # O/U 2.5" is a prop and has already returned.
        if _NON_SCORING_TOTAL_RE.search(lower):
            return "stat_total"
        if _SINGLE_INNING_RE.search(lower):
            return "inning_total"
        if any(x in lower for x in _HALF_PATTERNS):
            return "half_total"
        if any(x in lower for x in _QUARTER_PATTERNS):
            return "quarter_total"
        # #13754: "A vs. B: <Team> O/U N" (without "team") is one club's scoring
        # ladder, never the combined-game total. Period & non-scoring checks above
        # have already run so "1st Half <Team> O/U" stays period-scoped.
        if is_named_team_ou_market(name):
            return "team_total"
        # Name says "total" but no period marker — check ticker for period
        ticker_type = _classify_from_ticker(external_id) if external_id else None
        if ticker_type and ticker_type.endswith("_total"):
            return ticker_type  # half_total or quarter_total
        return "game_total"
    # Over/Under without "total" — check if it's a player prop or game total
    if "over" in lower or "under" in lower:
        # If a stat word precedes "Over/Under", it's a player prop
        # e.g., "Rebounds Over 8.5" vs just "Over 224.5"
        if _PLAYER_PROP_RE.search(name) and not _is_team_stat_market(name):
            return "player_prop"
        return "game_total"
    if "spread" in lower or "margin" in lower or "handicap" in lower:
        if _SINGLE_INNING_RE.search(lower):
            return "inning_spread"
        if any(x in lower for x in _HALF_PATTERNS):
            return "half_spread"
        if any(x in lower for x in _QUARTER_PATTERNS):
            return "quarter_spread"
        # Name says "spread" but no period marker — check ticker
        ticker_type = _classify_from_ticker(external_id) if external_id else None
        if ticker_type and ticker_type.endswith("_spread"):
            return ticker_type  # half_spread or quarter_spread
        return "spread"
    # Team-level stat markets: "Team at Team: Points" (no player name)
    if _is_team_stat_market(name):
        return "team_total"
    # Player props without over/under (e.g., "Trae Young Points").
    #
    # …EXCEPT A KALSHI GAME-WINNER SERIES (#10180). `_PLAYER_PROP_RE` has no
    # leading word boundary, so its `PA|RA` arms match the end of a team name —
    # "Game 1: New York Y vs Tampa Bay" (`KXMLBGAME-…`) read Tam-PA as a stat and
    # was served as a prop: "…vs Tampa Bay: 1+ — 55%", the hero's own number. A
    # series token ending in GAME is the game's winner on every one of the 80
    # such series measured (2026-10-02); falling through lets the arms below
    # classify it exactly as they classify "Game 1: Chicago WS vs Cleveland".
    # The regex itself is NOT changed here: tests for #1588/#1735/#5088/#4189
    # reach their subject only through that same Tampa/Mirra match (see #10180).
    if (
        _PLAYER_PROP_RE.search(name)
        and not _is_kalshi_game_winner_series(external_id)
        and not _is_extra_innings_market(name)
    ):
        return "player_prop"
    if "moneyline" in lower or "winner" in lower or "win" in lower:
        if _SINGLE_INNING_RE.search(lower):
            return "inning_winner"
        if any(x in lower for x in _HALF_PATTERNS):
            return "half_winner"
        if any(x in lower for x in _QUARTER_PATTERNS):
            return "quarter_winner"
        # Name says "winner" but no period marker — check ticker
        ticker_type = _classify_from_ticker(external_id) if external_id else None
        if ticker_type and ticker_type.endswith("_winner"):
            return ticker_type  # half_winner or quarter_winner
        # A winner of a MAP, SET, LEG, FRAME or PERIOD is not the game's winner
        # (#1529). The half/quarter/inning arms above have no name for those
        # segments, so "Counter-Strike: 1WIN vs B8 - Map 1 Winner", "Set 1
        # Winner: A vs B" and an NHL "2nd Period Winner" all fell through to
        # "moneyline". `names_a_contest_segment` is the scope test the
        # Polymarket condition refresh already asks (#4983); it is read off the
        # name only, so "Game Winner" and "Match Winner" stay moneylines.
        if _names_a_match_segment(name):
            return "segment_winner"
        return "moneyline"

    # ── Ticker-only fallback ───────────────────────────────────────────
    # Market name has no recognizable keywords at all.  Derive entirely
    # from the Kalshi ticker prefix when available.
    if external_id:
        ticker_type = _classify_from_ticker(external_id)
        if ticker_type != "other":
            return ticker_type

    # ── A title that is only the matchup (#1529) ───────────────────────
    # A segment-scoped matchup first: "Phantom Academy vs. Noir Verse: Map 1"
    # carries no "winner" word and its outcomes are the two sides, so it is the
    # map's winner — never the match's. It stays in the same `other` section it
    # was served in; only the label stops claiming nothing about it.
    if _names_a_match_segment(name):
        return "segment_winner"
    # Then the dominant real game-winner phrasing, which carries no English
    # winner word at all: Polymarket's "Yankees vs. Red Sox" on a condition hash.
    # This classifier only rescued it through a Kalshi `…GAME` ticker, so every
    # Polymarket bare-matchup winner was labelled `other`. The shared recognizer
    # decides it, so this route and the blend cannot disagree about one title.
    #
    # NOT when a Kalshi ticker names a period. Kalshi titles some period books
    # with the matchup alone ("Rays at Braves" on `KXMLBRFI`, the first inning),
    # and the ticker is then the only thing that says which part of the game is
    # priced; the shared recognizer reads the title first and would call it the
    # game. This refuses the whole measured period grammar (`KXMLBF5`, `KXEPL1H`,
    # `KXMLBRFI` …), so such a book is never labelled the game — and keeps its
    # place in the section the reader already sees it in. (Kalshi's F5 winner,
    # "Los Angeles Dodgers vs Milwaukee: First 5 Innings", is labelled a segment
    # just above and reads in `other` as a three-way card; `period_markets`
    # would put it behind the collapsed line browser.)
    #
    # Outcomes are not read here, and do not need to be: the player-contract
    # rescue in `_build_game_markets` and the projection's outcome pass both
    # treat `moneyline` exactly as they treat `other`, so a bare-matchup
    # CONTAINER whose legs are "Jaylen Brown: 25+" still serves them as props.
    if kalshi_series_period(external_id) is None and is_game_winner_market(
        name, external_id
    ):
        return "moneyline"
    return "other"


# Ticker-prefix → market type mapping.  Built once at import time so
# the hot path in _classify_game_market does a cheap dict lookup.
_KALSHI_PERIOD_LEAGUE_PREFIXES = (
    "nba", "nfl", "nhl", "mlb", "wnba", "mls", "ncaab", "ncaamb", "ncaaf"
)

_TICKER_PERIOD_MAP: dict[str, str] = {}
for _league in _KALSHI_PERIOD_LEAGUE_PREFIXES:
    for _h in ("1h", "2h"):
        _TICKER_PERIOD_MAP[f"kx{_league}{_h}total"] = "half_total"
        _TICKER_PERIOD_MAP[f"kx{_league}{_h}spread"] = "half_spread"
        _TICKER_PERIOD_MAP[f"kx{_league}{_h}winner"] = "half_winner"
    for _q in ("1q", "2q", "3q", "4q"):
        _TICKER_PERIOD_MAP[f"kx{_league}{_q}total"] = "quarter_total"
        _TICKER_PERIOD_MAP[f"kx{_league}{_q}spread"] = "quarter_spread"
        _TICKER_PERIOD_MAP[f"kx{_league}{_q}winner"] = "quarter_winner"

#: Leagues whose per-inning tickers Kalshi ships (`KXMLBINNINGTOTAL-…-7`,
#: `KXMLBINNINGWIN-…-3`). NAMED, never inferred — which is the whole point of
#: #4001. #3992 asked `"inning" in ticker_lower`, and `KXPGAWINNINGSCORE`
#: contains it, so golf's Winning Score classified as a baseball inning. A
#: prefix table cannot collide that way: `kxpgawinningscore` does not START with
#: `kxmlbinning…`. Same construction, and the same collision-freedom, as the
#: half/quarter entries above.
#:
#: A new baseball league listing per-inning markets is one line here. That is the
#: deliberate trade — a league we have not named keeps the old, loud failure
#: (an inning read as the game) rather than the quiet one this fixes (someone
#: else's market read as an inning).
_KALSHI_INNING_LEAGUE_PREFIXES = ("mlb",)

for _league in _KALSHI_INNING_LEAGUE_PREFIXES:
    _TICKER_PERIOD_MAP[f"kx{_league}inningtotal"] = "inning_total"
    _TICKER_PERIOD_MAP[f"kx{_league}inningspread"] = "inning_spread"
    # Kalshi truncates this one: the ticker is `…INNINGWIN`, not `…INNINGWINNER`,
    # unlike the half/quarter winners above. Measured on production 2026-09-08 —
    # `KXMLBINNINGTOTAL` and `KXMLBINNINGWIN` are the only inning roots that
    # exist, 1,170 markets each.
    _TICKER_PERIOD_MAP[f"kx{_league}inningwin"] = "inning_winner"


def _classify_from_ticker(external_id: str) -> str:
    """Derive market type from a Kalshi external_id (ticker).

    Returns a period-specific type (half_spread, quarter_total, …) or
    "other" if the ticker doesn't match any known period prefix.
    """
    ticker_lower = external_id.lower()
    for prefix, mtype in _TICKER_PERIOD_MAP.items():
        if ticker_lower.startswith(prefix):
            return mtype
    # Kalshi's per-inning tickers are entries in `_TICKER_PERIOD_MAP` above, and
    # are matched as PREFIXES rather than searched for as a substring (#4001).
    # `"inning" in ticker_lower` was the first cut of this rule (#3992) and it
    # matches `KXPGAWINNINGSCORE` — `kxpgaw·inning·score` — so golf's Winning
    # Score answered `inning_winner`, a baseball period, and would then have been
    # dropped from the projection pool by `_PM_PERIOD_SCOPES`.
    # Catch-all for base types when no period prefix matched.
    if "spread" in ticker_lower:
        return "spread"
    if "total" in ticker_lower:
        return "game_total"
    if "winner" in ticker_lower or "game" in ticker_lower:
        return "moneyline"
    return "other"

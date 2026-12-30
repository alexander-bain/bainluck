"""The tier-lexicographic search scorer — ruling 041, Q325.

Full prose, including the reconstruction provenance: ``docs/search-scoring-spec.md``.

Search ranks by **match class** first and by knobs only *within* a class, and an
entity ranks **only on evidence it owns**. Those two sentences are the whole
design, and each of them kills one of the two measured failure families:

* **Owned-evidence-only kills concept over-match.** Before this, an event
  concept could be derived from a MEMBER market and then ranked as though the
  concept itself had matched — so ``super bowl``, ``world series``, ``wwe`` and
  ``stranger things`` all answered with ``concept:event:awards:emmys``. The
  Emmys concept never matched any of those queries; a market underneath it did.
  A concept whose own name/aliases do not match is now UNRANKABLE, not
  low-ranked, because a bad answer that merely sorts late still wins whenever
  the good answers are absent.

* **Tier order kills fragment wins.** Before this, ``/typeahead`` assembled its
  answer from FIXED SLOTS — one hub, one team, two events, one concept, two
  markets — with no relevance signal anywhere in the merge. A team therefore
  took the top slot whatever it matched on, so ``ai`` answered
  ``1. FC Kaiserslautern`` (fragment: k-a-i-s...**ai**...), ``ipo`` answered
  ``Asteras Tripolis`` (tr-**ipo**-lis), and ``british open`` answered a team
  called ``Brito``. A fragment now lands in MC5 and can never outrank a real
  token match, whatever kind it is.

Both families were measured, not theorised: 2026-08-12 21:48Z against production
v3792, ``entity_top_1`` 30/44 with 14 failures, 11 of them in exactly these two
classes.

The tiers
---------
Lower is better. The order is **inviolable**: no knob setting may lift a
lower-priority class above a higher one. That is property 1 of the suite, and it
is the invariant the whole design rests on — the knobs exist so that ordering
*within* a class can be tuned without anyone having to re-argue the ordering
*between* classes.

===== ===================================================================
class  meaning
===== ===================================================================
MC0    exact full-alias equality, UNFOLDED (no stemming, no accent strip,
       no punctuation strip — see ``_exact_key``)
MC1    every query token present in the entity's OWN name (fold allowed)
MC1B   the query is a live PREFIX OF A WHOLE OWNED NAME — the unfinished
       form of MC0 (``yank`` -> the alias "Yankees"). #4519
MC2    prefix match on the last query token (the typeahead case: the user
       is still typing the final word)
MC3    partial token match — some, not all, query tokens present
MC4    outcome-only evidence: a market matching on its OWN outcomes
MC5    fragment / fuzzy (trigram)
None   UNRANKABLE — derived-only evidence, or no evidence at all
===== ===================================================================

Ties inside a class break by **kind**: market > event > team. The gold set
agrees with the ruling here — of the 14 measured failures, 10 want a market at
rank 1 and 3 want a team, which is the same ordering read off the data.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

# --- the tiers -------------------------------------------------------------

MC0_EXACT = 0
MC1_ALL_TOKENS = 1
#: #4519. A HALF-STEP, and the fraction is deliberate — read this before
#: "tidying" it into an integer.
#:
#: WHAT IT IS. MC0 says "the user typed this entity's name". MC1B says "the user
#: is still typing it": the whole query, folded, is a prefix of a whole name the
#: candidate OWNS. It is the unfinished form of MC0 and it sits exactly where
#: the unfinished form of an exact match belongs — under MC1 (a complete word is
#: worth more than an incomplete one) and over MC2.
#:
#: WHY IT HAD TO EXIST. MC2 could not tell these two apart, because both are a
#: live prefix of *some* token:
#:
#:     q=yank   team  "New York Yankees"  alias "Yankees"          <- the entity
#:     q=yank   mkt   "Colorado Rockies vs. New York Yankees
#:                     - 5th Inning Winner"                        <- landed mid-name
#:
#: Same class, so `KIND_ORDER` alone decided, and ruling 041's team FLOOR then
#: put the entity last: measured on production 2026-09-09 23:5xZ, `yank` served
#: five inning props and two fixture rows and NO team row inside the 7 slots.
#: One keystroke later `yankees` is MC0 on the alias and leads — so the whole
#: defect was that MC0 vanishes a character early with nothing beneath it.
#: #4461's own title is "typing 'yank' finds the Yankees".
#:
#: WHY IT IS NARROW, and this is the property that makes it safe: MC1 is checked
#: first, so MC1B can only fire on a query that is not a COMPLETE token of any
#: candidate's name. The moment the user finishes the word, every candidate
#: carrying that word is MC1 and outranks every MC1B one. `new`, `sox`, `red`,
#: `patriot`, `us open`, `nba mvp` are all complete tokens and are untouched.
#:
#: WHY 1.5 AND NOT A RENUMBER. Renumbering MC2..MC5 to open slot 2 — the shape
#: `KIND_ORDER` used for `entity_event` — would falsify **105 written references
#: to MC2/MC3/MC4/MC5** across 18 files, including `docs/rulings/041-…md` and
#: `docs/rulings/060-…md`, which are ratified text this lane may not restate.
#: Prose here cites the LABELS, so the labels must not move; the value only has
#: to sort. A float sorts. `rank_key`'s tuple is compared, never stored,
#: serialized or arithmetic'd (`evidence_to_wire` carries no class), so the
#: fraction cannot leak anywhere. `test_p1_tier_order_is_inviolable` proves the
#: ladder is still strictly increasing with it in place.
MC1B_OWN_NAME_PREFIX = 1.5
MC2_LAST_TOKEN_PREFIX = 2
MC3_PARTIAL_TOKENS = 3
MC4_OUTCOME_ONLY = 4
MC5_FRAGMENT = 5
UNRANKABLE = None

#: RATIFIED: market > event > team. Preserved exactly, at 2 > 3 > 4.
#:
#: `concept` and `hub` are NOT covered by the ratified text, so placing them is
#: a reconstruction judgment — recorded as such in docs/search-scoring-spec.md,
#: and it is one dict to flip if Alex rules otherwise.
#:
#: They sit ABOVE market, and that placement was MEASURED rather than chosen.
#: The first draft put a concept below the market it aggregates, which reads
#: plausibly and cost seven gold probes: `grammys` answered "Grammy Winner: Best
#: New Artist" instead of The Grammys, `world cup` answered "2030 FIFA World Cup
#: Champion" instead of the 2026 tournament, `us open` answered a market whose
#: name is BYTE-IDENTICAL to the concept it displaced. In every case both sit in
#: the same class and the concept is the tighter answer, so kind order is the
#: only thing deciding — and a hub or concept is the page the user is looking
#: for when they type its name, with the markets reachable from it. An aggregate
#: that matches as well as its members outranks them.
#:
#: The ratified market > event > team relation is untouched by this: it governs
#: the three kinds it names, and nothing here reorders them.
#:
#: `entity_event` (#4411, Alex 2026-09-09: "typing a player's name returns a pile
#: of props above the match itself") is the ONE case that outranks a market, and
#: it is not a re-litigation of the ratified relation — it is a different kind.
#: A plain `event` is a row the query merely LANDED ON; an `entity_event` is a row
#: the query NAMED, because the query's tokens sit inside one participant's own
#: name. `alcaraz` against "Ben Shelton vs Carlos Alcaraz" names a participant;
#: `nba mvp` against any game names none, so `nba mvp` still answers with the
#: award market and `british open` / `ai` / `ipo` are likewise untouched.
#:
#: This is the same shape as ruling 041's team floor: the entity does not win by
#: being an entity, it wins by matching something it OWNS. The difference is only
#: that a team owns an alias row and a tennis player owns nothing but the
#: participant field on the fixture, so there is no alias for it to win MC0 on.
#:
#: The numbers below moved (market 2 -> 3, event 3 -> 4, team 4 -> 5) purely to
#: open slot 2. Every PAIRWISE relation that existed before is identical; only
#: the new kind is interleaved. Nothing may read these as absolute values.
#: #4551/D107 inserted `entity_team` at slot 2 by the same method — every kind
#: below it moved down one and NO pairwise relation changed. Same warning: these
#: are positions in an order, never values to assert.
KIND_ORDER: dict[str, int] = {
    "event_concept": 0,
    "concept": 0,
    "hub": 1,
    "entity_team": 2,
    "entity_event": 3,
    "futures": 4,
    "market": 4,
    "event": 5,
    "team": 6,
}
_KIND_ORDER_FALLBACK = 9

#: The kind an `event` is promoted to when the query names one of its own
#: participants. Named rather than inlined so the route and the guard tests
#: cannot drift from the dict above by a typo — an unknown kind would silently
#: take `_KIND_ORDER_FALLBACK` and sort last, which is the opposite of the ship.
ENTITY_EVENT_KIND = "entity_event"

#: #4551/D107. The kind a `team` is promoted to when the query IS that team's
#: name. Above `entity_event` because Alex's sentence orders the two: "the ENTITY
#: leads — the team card / the player's next-or-last match — then its games".
#: When a team row exists the card is the entity and its game is the game; when
#: the query is a PLAYER there is no team row and the match is the entity, which
#: is why #4411's promotion had to exist separately rather than as this one.
ENTITY_TEAM_KIND = "entity_team"

#: The RESOLVED half of `KIND_ORDER` — every kind at or above `entity_event` in
#: precedence (concept 0, hub 1, entity_team 2, entity_event 3). A row of one of
#: these kinds earned its place by naming the thing the user typed: the query IS
#: the team's name (#4551), or it names the people playing (#4411). The kinds
#: BELOW it — futures 4, and the UNPROMOTED `event` 5 / `team` 6 — are rows the
#: query merely landed on.
#:
#: The boundary is expressed as a rank rather than a set of kind strings so it
#: cannot drift from `KIND_ORDER`: a kind reordered there moves this with it.
ENTITY_KIND_MAX_RANK = KIND_ORDER[ENTITY_EVENT_KIND]

# --- the knobs -------------------------------------------------------------
# FIVE knobs, against a ratified ceiling of eight. Every default here is
# PROVISIONAL until the measured run, and a move is accepted only if net flips
# >= 2*sqrt(f) on the test split, at most two moves per cycle, one ranking change
# in flight at a time. Knobs tune ordering WITHIN a class; none of them can move
# a candidate across one.

#: Fragment similarity at or above this is "a real fragment" and orders ahead of
#: weaker ones INSIDE MC5. It is not an admission gate — see `match_class`.
TRIGRAM_FLOOR = 0.30
#: Below this query length, fragment similarity earns no ordering credit at all;
#: two-character overlaps are noise and should not reorder anything.
MIN_FRAGMENT_LEN = 3
#: A last token shorter than this is too weak to carry MC2 on its own.
PREFIX_MIN_LEN = 2
#: #4519. A query shorter than this cannot carry MC1B, and the number is the one
#: `MIN_FRAGMENT_LEN` already argues for ("two-character overlaps are noise and
#: should not reorder anything") applied to the other end of the ladder.
#:
#: It is here specifically to keep the `ai` / `ipo` family closed. `ai` is a
#: prefix of the whole name "Aizawl FC", so without a floor the two-character
#: keystroke that this module's own docstring names as measured failure #2 would
#: come back through a new door — a team promoted over every market, on two
#: characters. `ipo` (3) is admitted and harmless: nothing is named "Ipo…".
OWN_NAME_PREFIX_MIN_LEN = 3
#: MC3 needs at least this fraction of the query's tokens present.
PARTIAL_MIN_COVERAGE = 0.5
#: Within a class and kind, a major professional league outranks the rest. This
#: is what separates `team:boston-bruins` from `team:belmont-bruins-ncaa` and
#: `team:new-england-patriots` from `team:california-baptist` — both are honest
#: MC1 token matches, so nothing above the knob layer can tell them apart.
PROMINENT_SPORT_KEYS: frozenset[str] = frozenset({
    "basketball_nba",
    "icehockey_nhl",
    "baseball_mlb",
    "americanfootball_nfl",
    "soccer_epl",
    "soccer_uefa_champs_league",
    "basketball_wnba",
    "mma_mixed_martial_arts",
})


# --- folding ---------------------------------------------------------------

_TOKEN_RE = re.compile(r"[0-9a-z]+")
_WS_RE = re.compile(r"\s+")


def _exact_key(text: str) -> str:
    """The MC0 key. Casefold and whitespace only — deliberately NOT a fold.

    "UNFOLDED" in the ruling means no stemming, no accent stripping and no
    punctuation stripping: at MC0 the claim is that the user typed the entity's
    name, so `Sao Paulo` must not become equal to `São Paulo` here (it can still
    meet at MC1). Casefold is retained because a typeahead query is typed
    lowercase by convention and case carries no meaning — that single point is
    the one reconstruction judgment inside MC0, and it is flagged in the spec.
    """
    return _WS_RE.sub(" ", unicodedata.normalize("NFC", text or "")).strip().casefold()


def _fold_text(text: str) -> str:
    """Whole-string fold: casefold, strip accents, collapse whitespace.

    LAT-P058/#1881. This is `_exact_key` PLUS accent stripping, and it exists
    because MC0 must stay unfolded while everything below it must not be.

    ``_fold_token`` already folds accents for MC1-MC4, so `köln` and `koln`
    have been the same token all along. `fragment_credit` was the one surface
    below MC0 still comparing raw text, so MC5 ordering was accent-sensitive in
    a way no tier above it was — and asymmetrically, which is the tell:

        query              vs  "FC Viktoria Köln 1904"      credit
        koln                                                0.0000
        köln                                                1.0000
        query              vs  "Vuelta a Espana 2026: ..."  credit
        vuelta a espana                                     1.0000
        vuelta a españa                                     0.4062

    Same entity, same query meaning, different within-tier credit purely on
    whether the user's keyboard supplied the diacritic. Measured 2026-08-14.

    NOT applied to `_exact_key`: ruling 041 makes MC0 exactly-equal-UNFOLDED,
    so `Sao Paulo` must not become equal to `São Paulo` there. They meet at MC1,
    which is the design. `test_p3_mc0_is_exact_and_unfolded` guards that, and
    `test_p11b` guards this.

    No plural strip — that is per-token and belongs to `_fold_token`.
    """
    folded = unicodedata.normalize("NFKD", (text or "").casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return _WS_RE.sub(" ", folded).strip()


def _fold_token(token: str) -> str:
    """MC1+ folding: casefold, strip accents, strip one trailing plural `s`."""
    t = unicodedata.normalize("NFKD", token.casefold())
    t = "".join(c for c in t if not unicodedata.combining(c))
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        t = t[:-1]
    return t


def tokens(text: str) -> tuple[str, ...]:
    """Folded token tuple. Order preserved; duplicates kept (the last token of a
    query is load-bearing for MC2, so this cannot return a set)."""
    lowered = unicodedata.normalize("NFKD", (text or "").casefold())
    lowered = "".join(c for c in lowered if not unicodedata.combining(c))
    return tuple(_fold_token(m) for m in _TOKEN_RE.findall(lowered))


def _name_tokens(text: str) -> tuple[str, ...]:
    """`tokens` WITHOUT the plural strip. Accents and case still fold.

    The recall tiers want `yankee` and `yankees` to be one token, because they
    are asking "did the user land on this row". #4411's promotion asks a
    different question — "did the user NAME this participant" — and there the
    plural is not noise, it is the whole difference between two entities:

        Jannik Sinner  (a tennis player)   vs  Sinners  (a Counter-Strike team)

    `_fold_token("Sinners")` is `"sinner"`, so under `tokens` the query `sinner`
    NAMES the esports roster and its live match is promoted over the player's.
    Measured on production 2026-09-09 (CERT-2392): `sinner` returned
    "Saint Sinners at Spirit Academy" and "NIP at Sinners" and no Jannik row.

    Accent folding is kept because it never merges two entities — `espana` and
    `España` are the same name typed on different keyboards. The plural does
    merge them, so it goes.

    The cost is that a singular query for a plural nickname (`yankee` against
    "New York Yankees") no longer promotes that team's game. That is the same
    shape as the Sinners case and cannot be told apart from it without knowing
    which strings are people, so the game still ranks exactly where it did
    before #4411.

    CORRECTED 2026-09-09 (#4551, D107). This paragraph used to end "the team's
    own card still answers such a query on MC0", and that sentence was FALSE:
    `_exact_key("yankee")` is `"yankee"` against the alias `"yankees"`, so there
    is no MC0 and nothing caught the row. Production served `yankee` five inning
    props and no team row at all. The card is answered instead by
    `query_is_entity_name` — which DOES fold the plural, and read that function
    for why doing so here would break Sinners while doing it there does not.
    """
    lowered = unicodedata.normalize("NFKD", (text or "").casefold())
    lowered = "".join(c for c in lowered if not unicodedata.combining(c))
    return tuple(_TOKEN_RE.findall(lowered))


def trigram_similarity(a: str, b: str) -> float:
    """Jaccard over padded 3-grams. Not Postgres' `similarity()` and not trying
    to be: MC5 is the bottom class, everything above it wins regardless, so this
    only has to decide whether a fragment is admitted at all."""
    def grams(s: str) -> set[str]:
        s = f"  {_WS_RE.sub(' ', (s or '').casefold().strip())} "
        return {s[i:i + 3] for i in range(len(s) - 2)} if len(s) >= 3 else set()

    ga, gb = grams(a), grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


# --- evidence --------------------------------------------------------------


@dataclass(frozen=True)
class Evidence:
    """Everything a candidate is allowed to rank on, and nothing else.

    The `derived` flag is the load-bearing field. It marks a candidate whose
    only basis for being here at all is content belonging to something else —
    an event concept assembled from a member market, most importantly. Such a
    candidate is UNRANKABLE: not demoted, EXCLUDED. Demotion is not enough,
    because the Emmys concept won `super bowl` in a result set where nothing
    else had claimed the top slot.
    """

    name: str
    aliases: tuple[str, ...] = ()
    outcomes: tuple[str, ...] = ()
    kind: str = "market"
    derived: bool = False
    sport_key: str | None = None
    #: Free tuple appended after every ruled term, for existing within-tier
    #: signals (volume, market_tier, commence_time...). Ascending = better.
    within_tier: tuple = field(default_factory=tuple)

    def owned_names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


def _query_prefixes_an_owned_name(query: str, ev: Evidence) -> bool:
    """Is the whole query a live prefix of a whole name this candidate owns?

    The MC1B test (#4519). Folded on both sides via `_fold_text`, so it inherits
    the accent symmetry #1881 measured — `koln` and `köln` are the same
    keystrokes here, as they are everywhere below MC0.

    THE WHOLE NAME, not a token inside it, and that asymmetry IS the class:

        query   owned name                                      prefix?
        yank    "Yankees"                        (team alias)     yes
        yank    "New York Yankees"               (team name)      no
        yank    "Colorado Rockies vs. New York
                 Yankees - 5th Inning Winner"    (market name)    no

    The team still wins, on the alias — which is the same mechanism ruling 041
    already relies on for MC0 (`red sox`, `yankees`), and the reason the route
    SELECTs `alternate_names` rather than only filtering on it. A candidate with
    its aliases withheld simply does not reach this class, which is a recall
    bug at the seam and `test_typeahead_evidence_boundary.py` owns it.

    Equality is not special-cased: an exact folded hit is already MC0 (unfolded)
    or MC1 (every token present) and returns before this is reached.
    """
    q_folded = _fold_text(query)
    if len(q_folded) < OWN_NAME_PREFIX_MIN_LEN:
        return False
    return any(
        _fold_text(own).startswith(q_folded)
        for own in ev.owned_names()
        if own
    )


def match_class(query: str, ev: Evidence) -> float | None:
    """The match class of `ev` against `query`, or None if it must not rank.

    Returns a number, not an int: MC1B is a half-step (see its definition). Read
    the result against the `MCn` names and never against a literal.
    """
    if ev.derived:
        # Owned-evidence-only. The entire Emmys family dies on this line.
        return UNRANKABLE

    q_exact = _exact_key(query)
    if not q_exact:
        return UNRANKABLE

    # MC0 — exact, unfolded, against the name or any alias it owns.
    for own in ev.owned_names():
        if own and _exact_key(own) == q_exact:
            return MC0_EXACT

    q_tokens = tokens(query)
    if not q_tokens:
        return UNRANKABLE

    name_tokens: set[str] = set()
    for own in ev.owned_names():
        name_tokens.update(tokens(own))

    if name_tokens:
        # MC1 — every query token present in a name it owns.
        present = [t for t in q_tokens if t in name_tokens]
        if len(present) == len(q_tokens):
            return MC1_ALL_TOKENS

        # MC1B (#4519) — the query is a live prefix of a whole owned NAME, not
        # merely of some token buried inside one. Checked AFTER MC1 on purpose:
        # a finished word beats an unfinished one, which is what keeps `sao
        # paulo` at MC1 (P3) and keeps this class off every query whose words
        # are complete.
        if _query_prefixes_an_owned_name(query, ev):
            return MC1B_OWN_NAME_PREFIX

        # MC2 — all but the last matched, and the last is a live prefix.
        last = q_tokens[-1]
        if (
            len(last) >= PREFIX_MIN_LEN
            and all(t in name_tokens for t in q_tokens[:-1])
            and any(nt.startswith(last) for nt in name_tokens)
        ):
            return MC2_LAST_TOKEN_PREFIX

        # MC3 — some of the query landed, but not all of it.
        if present and len(present) / len(q_tokens) >= PARTIAL_MIN_COVERAGE:
            return MC3_PARTIAL_TOKENS

    # MC4 — a market may rank on its OWN outcomes when its name says nothing.
    if ev.outcomes:
        outcome_tokens: set[str] = set()
        for o in ev.outcomes:
            outcome_tokens.update(tokens(o))
        if outcome_tokens and all(t in outcome_tokens for t in q_tokens):
            return MC4_OUTCOME_ONLY

    # MC5 — the floor. Where `brito`, `tripolis` and `kaiserslautern` live.
    #
    # Anything non-derived that got this far lands here rather than being
    # dropped, and the distinction is the ruling's, not a convenience: the ONLY
    # thing declared UNRANKABLE is derived-only evidence. Recall belongs to the
    # SQL that built the candidate set — it already decided this row is a
    # candidate — and a scorer that also filters is a scorer that can empty a
    # result set while claiming to have ordered it. This reorders; it never
    # removes. (An earlier draft of this function returned UNRANKABLE here. The
    # property suite's own specimen check caught it, which is what that check
    # is for.)
    return MC5_FRAGMENT


def fragment_credit(query: str, ev: Evidence) -> float:
    """How good a fragment match is, for ordering WITHIN MC5. 0.0 = none.

    Folded (`_fold_text`), not exact: MC5 sits below MC0, so the unfolded rule
    does not reach here. See `_fold_text` for the measured asymmetry this closes
    (#1881). Folding can only ever RAISE a credit — accents are removed from both
    sides, so every containment and every shared trigram that held before still
    holds — which is why it cannot demote a candidate that ranks today (P5's
    monotonicity, extended to the fragment term).
    """
    q_folded = _fold_text(query)
    if len(q_folded) < MIN_FRAGMENT_LEN:
        return 0.0
    best = 0.0
    for own in ev.owned_names():
        if not own:
            continue
        own_folded = _fold_text(own)
        if q_folded in own_folded or own_folded in q_folded:
            best = max(best, 1.0)
            continue
        sim = trigram_similarity(q_folded, own_folded)
        if sim >= TRIGRAM_FLOOR:
            best = max(best, sim)
    return best


def kind_rank(kind: str) -> int:
    return KIND_ORDER.get((kind or "").lower(), _KIND_ORDER_FALLBACK)


def query_names_participant(query: str, participants: Iterable[str | None]) -> bool:
    """Does `query` name the people/teams playing, rather than merely land on the row?

    The test for promoting an `event` to `ENTITY_EVENT_KIND` (#4411). True when
    every query token appears somewhere in the participants' OWN names.

    Tokenised with `_name_tokens`, which is `tokens` minus the plural strip.
    That is DELIBERATELY stricter than the class that admitted the row: MC1 asks
    whether the query landed here, this asks whether the query named the people
    playing, and `sinner` lands on the Counter-Strike roster "Sinners" without
    naming Jannik. Read `_name_tokens` for the measurement (CERT-2392).

    The participants are read as a UNION rather than one-at-a-time on purpose,
    and that is what makes the rule produce Alex's ordering for BOTH halves of
    what he said:

    * `alcaraz` -> "Ben Shelton" + "Carlos Alcaraz" -> True. The player has no
      team row, so his match IS the entity and it leads.
    * `red sox` -> "Boston Red Sox" + "New York Yankees" -> True. Here the team
      row also exists and wins on MC0 against its own alias, which outranks
      every MC1 candidate whatever its kind. So the order comes out team card,
      then its game, then props — "leads with the entity, then its games, then
      props", exactly.
    * `shelton alcaraz` -> True, because a matchup query names both of them.
      One-at-a-time would have made the fixture itself lose to its own props.

    What it must NOT do is fire on a query that named something else about the
    row. `us open`, `tennis`, `nba mvp` and `british open` all land on plenty of
    fixtures through the tournament/sport-alias recall arms, and none of them
    appears in a participant name, so all of them return False and the ratified
    market > event relation continues to decide those exactly as it does today.

    * `sinner` -> "NIP" + "Sinners" -> False, and `sinners` -> True. The plural
      is the entity boundary, not a spelling of the same word.
    """
    q_tokens = _name_tokens(query)
    if not q_tokens:
        return False
    owned: set[str] = set()
    for p in participants:
        if p:
            owned.update(_name_tokens(p))
    if not owned:
        return False
    return all(t in owned for t in q_tokens)


def query_names_both_sides(query: str, home: str | None, away: str | None) -> bool:
    """Is `query` a MATCHUP — does it name each side of this game separately? (#8428)

    `query_names_participant` reads the two names as a union, so `cowboys` and
    `dallas washington` both pass it. This asks the narrower question the
    dropdown needs before it offers the last meeting beside the next one: did
    the reader type one side AND the other? True when every query token is
    owned by one of the two names (the union rule, unchanged) and, in addition,
    at least one token names the home side and not the away side, and at least
    one names the away side and not the home side.

    The "and not the other side" is the load-bearing half. Without it `new york`
    against *New York Mets at New York Yankees* would read as a matchup — the
    same token lands on both names — when the reader has only typed a city.
    Order-free: `washington dallas` names the same two sides as
    `dallas washington`, whichever of them is at home.
    """
    q_tokens = _name_tokens(query)
    if not q_tokens:
        return False
    home_tokens = set(_name_tokens(home or ""))
    away_tokens = set(_name_tokens(away or ""))
    if not home_tokens or not away_tokens:
        return False
    if not all(t in home_tokens or t in away_tokens for t in q_tokens):
        return False
    return any(t in home_tokens and t not in away_tokens for t in q_tokens) and any(
        t in away_tokens and t not in home_tokens for t in q_tokens
    )


def query_is_entity_name(query: str, names: Iterable[str | None]) -> bool:
    """Is `query` one of these names, rather than a word appearing inside one?

    The test for promoting a `team` to `ENTITY_TEAM_KIND` (#4551, D107). True
    when the query's folded token tuple EQUALS the folded token tuple of some
    whole name the candidate owns — its display name, an `alternate_names`
    entry, or its abbreviation.

    WHY EQUALITY AND NOT `query_names_participant`'s SUBSET. The two predicates
    answer the same question about different shapes, and the shape decides the
    form. `participants` is a UNION of two people's full names, so subset is the
    only thing expressible there — nobody types "Ben Shelton Carlos Alcaraz" and
    the union has no member the query could equal. A team owns a SET OF WHOLE
    ALIASES, one of which is the short form a reader actually types, so equality
    against a whole alias is available; and it has to be used, because subset is
    measurably too loose here:

        query   subset against "New York Yankees" + ("New York", "Yankees")
        new     TRUE  — and `new` is not a team name, it is a token inside two
        york    TRUE  — of them. Promoting on either reverses ruling 041 for a
                        query Alex's rule never covered.
        yankee  TRUE  } equality also TRUE — the query IS the alias "Yankees",
        yankees TRUE  } one keystroke short of the plural in the first case.

    `test_a_complete_word_still_beats_an_unfinished_one` (#4519) is the guard
    that fails if this is ever loosened to subset: it pins `new` answering with
    the market, which is the ratified relation and not a bug.

    WHY THE PLURAL IS FOLDED HERE AND NOT IN `query_names_participant`. `tokens`
    strips one trailing plural, so `yankee` and `Yankees` are one token and the
    equality holds — which is the entire point of #4551, since `yankee` is the
    keystroke that reaches no MC0. The Sinner/Sinners entity boundary that made
    `_name_tokens` necessary for participants is NOT reintroduced by this,
    because the plural-namesake rule in `rank` is a property of the RESULT SET
    and fires independently of kind:

    * `yankee`: no candidate carries `yankee` unfolded, so the gate is CLOSED,
      no penalty is applied to anything, and the promotion decides. Correct.
    * `sinner` with a Counter-Strike roster called "Sinners": the outcome
      "Jannik Sinner" carries the token unfolded, so the gate is OPEN, the
      roster lands ONLY by the plural fold, and it takes the namesake penalty —
      which sorts ahead of `mc` in the key and therefore outranks this
      promotion. The roster is promoted and still loses, which is the design.

    Read the block above `_owned_text` for that gate; it was built for exactly
    this pair and names `yankee` as the case it must keep working.

    Case and accents fold (`tokens`), so `Real Sociedad` answers `real sociedad`
    and `koln` answers `Köln`. Whitespace and punctuation are not compared at
    all — the comparison is on TOKENS, so `red sox` equals "Red Sox" and
    `sao paulo` equals "São Paulo".
    """
    q_tokens = tokens(query)
    if not q_tokens:
        return False
    return any(name and tokens(name) == q_tokens for name in names)


def query_resolves_team(query: str, ev: Evidence) -> bool:
    """Is this team the ENTITY the query names — typed in full, or still being typed?

    #4615. D107's order is "the team card, then its games, then props". The card
    half is the team reaching `ENTITY_TEAM_KIND` (the query IS a whole owned name,
    `yankee` -> "Yankees") or MC1B (the query is the unfinished form of one,
    `dodg` -> "Dodgers"). This is that test, so the route can extend the same
    verdict to the team's OWN fixtures — which `query_names_participant` cannot
    give them: it reads `_name_tokens`, which refuses both the plural fold and a
    prefix, and on production both queries served the game under four inning
    props of itself.

    `ev` must already carry the route's kind decision (`_typeahead_evidence`),
    which is where `ENTITY_TEAM_KIND` is assigned. A team the query merely lands
    on — `angel`, `new`, `york`: a token, or part of one, INSIDE a name — is not
    resolved, and its games keep the ratified market > event relation (ruling
    041). (`angeles` promotes the game anyway, through #4411's participant rule.)

    The plural boundary (CERT-2392) is not reopened: a roster resolved only by
    the fold while something in the set carries the query unfolded takes the
    namesake penalty, and so does its fixture, which lands by the same fold. The
    penalty sorts ahead of kind.
    """
    if ev.kind == ENTITY_TEAM_KIND:
        return True
    return ev.kind == "team" and match_class(query, ev) == MC1B_OWN_NAME_PREFIX


# --- the plural namesake rule (#4411, CERT-2399) ----------------------------
#
# `sinner` on production led with "Counter-Strike: NIP vs Sinners - Map 1
# Winner" and "- Map 2 Winner", and Jannik's own US Open field came third. The
# plural strip is why: `tokens("Sinners")` is `("sinner",)`, so the esports
# roster is an MC1 name match while the tennis field — which carries "Jannik
# Sinner" only in its OUTCOMES — is MC4. Class comes first and is inviolable, so
# a namesake roster beat the player every time.
#
# The fix does NOT touch `match_class` or `rank_key`. Every tier property in
# `test_search_match_class_properties.py` is asserted on those two, and they all
# hold unchanged, because the rule cannot be expressed per-candidate without
# breaking a case that matters more:
#
#   `yankee` against "New York Yankees" is the SAME SHAPE as `sinner` against
#   "Sinners" — a singular query reaching a plural name through the fold — and
#   demoting it would break "typing a team name finds the team".
#
# What separates them is not the candidate, it is the RESULT SET. When the user
# types `sinner`, something in the set really is called that (the outcome
# "Jannik Sinner"). When they type `yankee`, nothing is: every candidate says
# "Yankees", so the fold is doing legitimate recall work and must be left alone.
#
# Hence two conditions, and the rule fires only when BOTH hold:
#
#   1. GATE, over the whole set: some candidate carries every query token
#      UNFOLDED, as a whole token, in a name/alias/outcome it owns.
#   2. PER-CANDIDATE: this candidate matched ONLY through the plural fold — it
#      lands folded and does not land strictly.
#
# With the gate closed the penalty is 0 for every candidate and the ordering is
# byte-for-byte what it was, which is what makes this safe to put in front of a
# scorer this much depends on.


def _owned_text(ev: Evidence) -> tuple[str, ...]:
    """Every string the candidate owns — the names it answers to and the
    outcomes it may rank on. The union `match_class` reads across MC0-MC4."""
    return (*ev.owned_names(), *ev.outcomes)


def _query_lands_strictly(query: str, ev: Evidence) -> bool:
    """Every query token appears UNFOLDED as a whole token in owned text.

    "Strictly" is only about the plural: `_name_tokens` still folds case and
    accents, because neither ever merges two entities.
    """
    q = _name_tokens(query)
    if not q:
        return False
    owned: set[str] = set()
    for text in _owned_text(ev):
        if text:
            owned.update(_name_tokens(text))
    return bool(owned) and all(t in owned for t in q)


def _lands_only_by_plural_fold(query: str, ev: Evidence) -> bool:
    """The plural strip is the ONLY reason this candidate matched at all."""
    if _query_lands_strictly(query, ev):
        return False
    q = tokens(query)
    if not q:
        return False
    owned: set[str] = set()
    for text in _owned_text(ev):
        if text:
            owned.update(tokens(text))
    return bool(owned) and all(t in owned for t in q)


def rank_key(query: str, ev: Evidence) -> tuple | None:
    """Sort key for one candidate, ascending. None means: do not rank it.

    The tuple is lexicographic and the class comes FIRST, which is the whole
    guarantee: no later term — kind, prominence, volume, recency — can lift a
    candidate over one in a better class.
    """
    mc = match_class(query, ev)
    if mc is UNRANKABLE:
        return None
    prominence = 0 if (ev.sport_key or "") in PROMINENT_SPORT_KEYS else 1
    # Negated so that a BETTER fragment sorts earlier under an ascending key.
    # Constant across MC0-MC4 candidates of equal class, so it cannot perturb
    # any ordering that the classes above already settled.
    fragment = -fragment_credit(query, ev) if mc == MC5_FRAGMENT else 0.0
    return (mc, kind_rank(ev.kind), prominence, fragment, *ev.within_tier)


# --- the evidence wire form ------------------------------------------------
#
# ONE definition of how an `Evidence` crosses a process boundary, owned by the
# module that owns `Evidence`. Both consumers import it: the endpoint echoes
# with `evidence_to_wire`, the offline harness rebuilds with
# `evidence_from_wire`. That is what "the harness and the endpoint agree by
# construction" means operationally — not two mappings kept in sync by care.
#
# WHY THIS EXISTS, MEASURED (LAT-P050, 2026-08-13, production v3804):
# the harness used to hand-roll `Evidence(name=display_name, kind=kind)` — two
# of six fields — off the typeahead RESPONSE. But the response is not the
# evidence: `typeahead_search` pops `_derived`, `_aliases` and `_outcome_names`
# before returning, precisely because they are ranking inputs and not payload.
# So the harness re-ranked production's own output with the evidence removed and
# scored 30/44 against production's measured 35/44 — it DEMOTED five correct
# answers (bruins, celtics, patriots, red-sox, yankees), every one a team that
# production had ranked MC0 on an alternate name the response strips. A team
# with its aliases withheld drops MC0 -> MC1, ties with a market, and loses on
# `KIND_ORDER` (team 4, market 2).
#
# That is the same withheld-evidence defect the ROUTE has now been fixed for
# three times (#1836, #1839, #1843) — committed by the instrument that grades
# the fixes, which is why a projected 39-41 band was published against an actual
# 32. An instrument cannot be trusted to measure a class of bug it contains.
#
#: Keys of the wire form. Frozen as data so a field added to `Evidence` without
#: a decision here fails the round-trip test instead of silently not crossing.
EVIDENCE_WIRE_KEYS: tuple[str, ...] = (
    "name",
    "aliases",
    "outcomes",
    "kind",
    "derived",
    "sport_key",
    "within_tier",
)


def evidence_to_wire(ev: Evidence) -> dict:
    """Serialize the evidence a candidate was actually ranked on, JSON-safely."""
    return {
        "name": ev.name,
        "aliases": list(ev.aliases),
        "outcomes": list(ev.outcomes),
        "kind": ev.kind,
        "derived": bool(ev.derived),
        "sport_key": ev.sport_key,
        "within_tier": list(ev.within_tier),
    }


def evidence_from_wire(payload: dict) -> Evidence:
    """Rebuild an `Evidence` from `evidence_to_wire`. Round-trip exact."""
    return Evidence(
        name=payload.get("name") or "",
        aliases=tuple(payload.get("aliases") or ()),
        outcomes=tuple(payload.get("outcomes") or ()),
        kind=payload.get("kind") or "market",
        derived=bool(payload.get("derived")),
        sport_key=payload.get("sport_key"),
        within_tier=tuple(payload.get("within_tier") or ()),
    )


def rank_with_keys(
    query: str, candidates: list[tuple[Evidence, object]]
) -> list[tuple[tuple, object]]:
    """`rank`, but each surviving payload keeps the key it was sorted on.

    WHY THIS EXISTS RATHER THAN A SECOND `rank_key` PASS AT THE CALL SITE
    (#4614). A caller that needs to know how the scorer ordered the page — the
    typeahead's headline reservation does, so that it can refuse to jump a
    resolved entity — could rebuild the keys itself from the same evidence. It
    would get the right answer today and be a second rule tomorrow: the full key
    is NOT `rank_key`'s tuple, it is that tuple behind the plural-namesake
    penalty, which is a property of the whole candidate SET and so cannot be
    recomputed one row at a time. Two derivations that can disagree is the exact
    class of bug the evidence echo in `typeahead_search` exists to eliminate one
    level up, so the ordering is derived ONCE here and read by both consumers.

    The key's shape is `(namesake, *rank_key(...))`; `FULL_KEY_KIND_RANK_INDEX`
    names the one field a consumer reads, so the tuple can grow a term without
    silently re-aiming anybody's index.
    """
    gate = any(_query_lands_strictly(query, ev) for ev, _ in candidates)
    keyed = []
    for i, (ev, payload) in enumerate(candidates):
        k = rank_key(query, ev)
        if k is None:
            continue
        namesake = 1 if (gate and _lands_only_by_plural_fold(query, ev)) else 0
        keyed.append(((namesake, *k), i, payload))
    keyed.sort(key=lambda row: (row[0], row[1]))
    # Rank only the admitted dropdown markets, before the seven-row cut.
    # Keep the resolved entity prefix and each row's own evidence together.
    from app.utils.search_instant_page import headline

    page = [(key, payload) for key, _, payload in keyed]
    winner = headline(
        query,
        [row for _, row in page if isinstance(row, dict) and row.get("type") == "futures"],
        dropdown=True,
    )
    if winner is not None:
        start = entity_prefix_len(page)
        index = next(i for i, (_, row) in enumerate(page) if row is winner)
        if index > start:
            page.insert(start, page.pop(index))
    return page


#: Where `kind_rank` sits inside the full key `rank_with_keys` returns —
#: `(namesake, mc, kind_rank, ...)`. Named because a consumer indexing a tuple
#: by a literal is how a key that grows a term re-aims a guard silently.
FULL_KEY_KIND_RANK_INDEX = 2


def entity_prefix_len(keyed: list[tuple[tuple, object]]) -> int:
    """How many rows at the FRONT of a ranked page are resolved-entity rows.

    The scorer sorts by class then kind, so these rows are contiguous at the top
    by construction — the count is a scan, not a search. Consumers use it as a
    FLOOR: a later reordering may rearrange what follows, but it may not lift a
    row above the entity block the scorer already settled (#4614, #5059 — "a
    later headline promotion can never override entity/game ordering").

    Total: an empty page, a key too short to carry a kind, and a page whose first
    row is already unresolved all return 0, which restores the caller's previous
    behaviour exactly.
    """
    n = 0
    for key, _payload in keyed:
        if len(key) <= FULL_KEY_KIND_RANK_INDEX:
            break
        if key[FULL_KEY_KIND_RANK_INDEX] > ENTITY_KIND_MAX_RANK:
            break
        n += 1
    return n


def rank(query: str, candidates: list[tuple[Evidence, object]]) -> list[object]:
    """Rank `(evidence, payload)` pairs, dropping every UNRANKABLE one.

    Stable: candidates that tie on the full key keep their input order, so an
    upstream ordering that already means something is preserved rather than
    scrambled.

    Carries the plural-namesake rule (#4411), which is a property of the SET and
    so cannot live in `rank_key`. Read the block above `_owned_text` for why the
    gate is what keeps `yankee` working. When the gate is closed — the ordinary
    case — every penalty is 0 and this returns exactly what it always did.
    """
    return [payload for _key, payload in rank_with_keys(query, candidates)]

"""
Unified Event Registry — single entry point for event creation and matching.

All sources (Odds API, ESPN, StatPal, Kalshi, Polymarket) call find_or_create_event()
when they encounter a game. First source in creates the event; every subsequent source
finds it and attaches its source ID. No duplicates.

Matching cascade:
1. Exact source ID — check if this source already claimed an event
2. Cross-source ID — check if ANY source already claimed it via other ID columns
3. Structured match — sport + commence_time ± _MATCH_WINDOW (28h) + names_match on both
   teams, reachable ONLY for an id-anchored claim (ruling 048; see below)
4. Create — no match found, create new event, tagged with its provenance

── Ruling 048: an id-less claim never absorbs; it creates ──────────────

Absorption requires an **id-anchored correspondence**. There are exactly two arms:

  A. SHARED id — the claim's provider id is already on the candidate row. That is Step 1,
     and it needs no window and no names.
  B. DEREFERENCED id — the claim's id resolves, via *its own provider's schedule*, to the
     teams and date it presents. The id is not shared with the candidate, but the teams and
     date being matched carry that id's authority rather than a parsed label. This is the
     legitimate cross-source join (an ESPN claim finding the row Odds API created), and it
     is what ``EventClaim.schedule_derived`` attests.

A claim that fits neither arm CREATES. No time window, no name match, no heuristic — because
for two distinct games between the same clubs in the same window with no id in common there
is no discriminating signal at all, and any matcher able to join two same-game claims is the
same operation that destroys a doubleheader. Five certification rounds (C-CERT-1801-R1..R4)
each moved a threshold inside that design and each produced a new specimen class.

Duplicates therefore go up. That is the declared, bounded cost — bounded because id-keyed
reconciliation drains them as ids arrive — and it is the right side of an asymmetry: a
duplicate is visible and reversible, a wrong absorption is neither.

See ``docs/rulings/048-an-id-less-claim-never-absorbs.md`` and ruling 042 (dereference the id,
never the label). CLAUDE.md gotcha #32 is amended by this ruling.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Event, Sport
from app.services.anchor_channel import (
    COLLISION,
    anchor_key_for_claim,
    duplicate_tag,
    find_event_by_anchor,
    record_anchor,
)
from app.utils.authority_agreement import is_placeholder
from app.utils.espn_helpers import commence_correction_inverts_completion
from app.utils.espn_id_stamp import espn_id_holder
from app.utils.event_completion import (
    KALSHI_TICKER_TIME_COMMENCE_SOURCE,
    POLYMARKET_VENUE_COMMENCE_SOURCE,
    settlement_is_a_staleness_artifact,
)
from app.utils.game_pairing import Pairing, pair_verdict
from app.utils.kalshi_occurrence_start import KALSHI_OCCURRENCE_TIMED_SOURCES
from app.utils.name_normalization import names_match_one_team
from app.utils.provider_anchor_keys import SCALAR_DERIVED_ID_COLUMNS
from app.utils.venue_club_spellings import other_college_names

logger = logging.getLogger(__name__)

# Source priority for field updates (higher index = higher priority)
_SOURCE_PRIORITY = {
    "kalshi": 0,
    # #9827: the HHMM instant a Kalshi esports ticker names. The same authority
    # as `kalshi` (same venue, same row), so the same rank: a schedule source
    # still corrects it, and it never corrects one.
    "kalshi_ticker_time": 0,
    "polymarket": 0,
    # #6073. The SAME authority as `polymarket` — same provider, same row — and
    # ranked identically on purpose. The string differs only to record which of
    # Gamma's two time fields answered (`startTime`, the fixture instant, rather
    # than `startDate`, the listing stamp), so the reach of that fix is
    # countable. Ranking it above `polymarket` would be a different change: it
    # would stop odds_api/ESPN/StatPal correcting the row, and a venue's own
    # fixture time is a good start, not a better one than the schedule's.
    #
    # CORRECTED (#6073 rung 2). The first version of this comment said the entry
    # was here "so a later poll of the same market can still revise its OWN
    # reading (q066b, `same_record_revision`, which requires membership)". That
    # was wrong about its own mechanism and the entry was therefore a no-op:
    # `claim_is_same_record` returns False for `polymarket` UNCONDITIONALLY (no
    # id column on `events`), so `same_record_revision` can never be True for a
    # Polymarket claim whatever this dict says — and even if it were, that clause
    # tests `incoming_source == current_source`, which `polymarket_venue` against
    # `polymarket` fails. Membership at rank 0 buys nothing on its own.
    #
    # What actually carries the revision is the named third clause in
    # `commence_time_write_authorized` below. The entry stays because that clause
    # reads the same table and an unlisted incoming source is refused there too.
    POLYMARKET_VENUE_COMMENCE_SOURCE: 0,
    "odds_api": 1,
    "statpal": 2,
    "espn": 3,
    # MLB's OWN published schedule, reached only by the attended repair rail and
    # only after matching a Final on both teams AND the final score. It outranks
    # every poller because it is not a poll — it is the league saying when the
    # game started. Ranked above `espn` deliberately: ESPN is an excellent
    # secondary, and #1947 holds three `espn_id` values shared by genuinely
    # different games, so it is not the last word on MLB timing.
    "mlb_schedule_repair": 4,
}


def polymarket_venue_corrects_its_own_listing(
    current_source: Optional[str], incoming_source: Optional[str],
) -> bool:
    """Is this Gamma's fixture instant replacing Gamma's listing stamp? (#6073)

    ONE provider, TWO fields of ONE payload, and one of them is simply the wrong
    field to have read. `commence_time` for a Polymarket row is Gamma's
    ``startDate``, the moment the market was PUBLISHED; ``venue_game_start`` is
    its ``startTime``, the fixture instant. Four ITF fixtures on production
    2026-09-14 were minted 11.0h, 12.8h, 12.8h and 17.8h early because the mint
    read the first — event 15312412 badged ``LIVE`` at 04:55Z for a 13:00Z match.

    **DIRECTIONAL, and that is the whole design.** The venue instant may correct
    the listing stamp; the listing stamp may never come back over the venue
    instant. That asymmetry is why this is not expressible as either of the two
    clauses above:

    * it is not a PRIORITY bump — ranking ``polymarket_venue`` above
      ``polymarket`` would also put it level with ``odds_api`` and, under the
      strict ``>``, would stop The Odds API, ESPN and StatPal correcting the row.
      A venue's own fixture time is a good start, not a better one than a
      schedule's, and the rank must keep saying so;
    * it is not ``same_record_revision`` — that clause is symmetric by
      construction (``incoming_source == current_source``) and is gated on
      ``claim_is_same_record``, which is False for Polymarket by definition
      (no id column on ``events``).

    ``current_source`` may also already BE ``polymarket_venue``: Gamma moves a
    fixture time, and the tie rule would otherwise freeze whichever reading we
    happened to see first — the same argument q066b makes for The Odds API.

    ``None`` is deliberately NOT accepted as a current source. Unknown provenance
    is most of the table and much of it predates ``commence_time_source``
    entirely; a row whose start we cannot attribute to Polymarket is not a row
    Polymarket is correcting, and the general "unknown confers no immunity" rule
    above is about OUTRANKING, which this is not.
    """
    return (
        incoming_source == POLYMARKET_VENUE_COMMENCE_SOURCE
        and current_source in ("polymarket", POLYMARKET_VENUE_COMMENCE_SOURCE)
    )


def polymarket_venue_corrects_a_kalshi_expiration(
    current_source: Optional[str], incoming_source: Optional[str],
) -> bool:
    """Is Gamma's fixture instant replacing Kalshi's expected-expiration? (#8722)

    A start stamped ``kalshi``/``kalshi_occurrence`` is not a start. It is
    Kalshi's ``occurrence_datetime`` — byte-identical to
    ``expected_expiration_time``, the instant the contract is expected to
    resolve, i.e. AFTER the match (#5905 read it at the venue;
    :data:`app.utils.kalshi_occurrence_start.KALSHI_OCCURRENCE_TIMED_SOURCES` is
    that set). Gamma's ``startTime`` is the venue's published fixture instant.
    Both rank 0, so the tie rule froze the expiration in place.

    Specimen, event 15318449 (Laver Cup doubles, 2026-09-25): stored 22:30Z
    ``kalshi`` = ``KXLAVERCUPDOUBLESMATCH-…`` expected expiration; Polymarket
    Gamma 1074594 ``startTime`` 19:30Z; the match was over when the page read
    "Starts in 43m".

    **DIRECTIONAL**, like :func:`polymarket_venue_corrects_its_own_listing`: the
    fixture instant may replace the expiration, and a Kalshi claim can never
    come back over ``polymarket_venue`` (the tie rule still refuses it). Not a
    rank bump — that would also stop The Odds API, ESPN and StatPal correcting
    either. ``kalshi_ticker`` is absent on purpose: it is a DATE at midnight,
    not this instant, and the date/hour question is a different one.

    The PAIRING is not this predicate's to vouch for: every rail that writes
    ``polymarket_venue`` onto a linked row asks its own link validation first
    (Phase 1.5: ``phase15_link_is_valid_for_redate``; the link itself passed the
    ≤3h venue-fixture guard).
    """
    return (
        incoming_source == POLYMARKET_VENUE_COMMENCE_SOURCE
        and current_source in KALSHI_OCCURRENCE_TIMED_SOURCES
    )


def kalshi_ticker_time_corrects_a_kalshi_expiration(
    current_source: Optional[str], incoming_source: Optional[str],
) -> bool:
    """Is a Kalshi esports ticker's HHMM replacing Kalshi's own expiration? (#9827)

    ONE venue, TWO fields, and one of them is the wrong field to have read —
    #6073's shape on the Kalshi side. ``kalshi``/``kalshi_occurrence`` is
    ``occurrence_datetime``, the expected EXPIRATION; ``kalshi_ticker_time`` is
    the start the same market's ticker names. Specimen, event 15321207 (CS2,
    Passion Academy v Revenge): stored 14:30Z ``kalshi``,
    ``KXCS2GAME-26OCT010630PSNAREV`` names 10:30Z, Polymarket's fixture 10:30Z.
    Both rank 0, so the tie rule froze the expiration in place on every one of
    the rows minted before #9827's mint arm, and nothing re-dated them.

    **DIRECTIONAL**, like the two Polymarket clauses above: the ticker's start
    may replace the expiration, and a ``kalshi`` claim can never come back over
    ``kalshi_ticker_time`` (the tie rule still refuses it). Not a rank bump —
    that would stop a schedule source correcting it. ``kalshi_ticker`` (a DATE at
    midnight) is absent on purpose, as it is from #8722's clause.

    The PAIRING and the DIRECTION of the move are not this predicate's to vouch
    for: Phase 1.5's :func:`kalshi_esports_ticker_redate` moves a row only
    EARLIER, inside the esports window, when every esports ticker on the row
    names the one instant, and after ``phase15_link_is_valid_for_redate``.
    """
    return (
        incoming_source == KALSHI_TICKER_TIME_COMMENCE_SOURCE
        and current_source in KALSHI_OCCURRENCE_TIMED_SOURCES
    )


def commence_time_write_authorized(
    current_source: Optional[str],
    incoming_source: Optional[str],
    *,
    same_record_revision: bool = False,
) -> tuple[bool, str]:
    """May ``incoming_source`` overwrite a ``commence_time`` written by
    ``current_source``? Returns ``(authorized, reason)``.

    Extracted as a named predicate for #2018 so that **every** rail writing
    `events.commence_time` shares one authority rule instead of each deciding
    locally. `repair_inverted_mlb_events` previously stamped its own source
    unconditionally — fine while it had one well-behaved caller, and the #1980
    manufacturer shape one table over the moment it had two.

    Two asymmetries, both deliberate:

    * **A tie loses.** Two readings from the same authority disagreeing is a data
      question, not a licence for whichever poll ran last. Strict ``>``, matching
      what ``_update_fields_by_priority`` has always done.
    * **Unknown ranks 0 on BOTH sides, which is not symmetric in effect.** An
      unknown *current* source confers no immunity — otherwise the rows with the
      worst provenance become the only unfixable ones. An unknown *incoming*
      source has no established authority and loses to everything known. So
      provenance we cannot vouch for may be corrected, and may not correct.

    ── ``same_record_revision``: a provider may revise its OWN reading (q066b) ──

    "A tie loses" is right about two *rivals* and wrong about one *record*. When
    the incoming claim's provider id is ALREADY the id on this row — Step 1, an
    exact-id match, no window and no names — the two readings are not two
    authorities disagreeing. They are one provider's row at two points in time,
    and the later one is the provider correcting itself. Refusing it does not
    hold a line; it freezes whatever the provider happened to publish first.

    Measured on the live US Open slate, 2026-09-01: The Odds API publishes the
    whole next day at one session-start default — all 21 ATP and 20 WTA matches
    at ``2026-09-02T15:00:00Z``, because no order of play exists yet — and then
    STAGGERS THE SAME EVENT IDS to real times once it does (Sep 1 read back
    15:00, 16:10, 16:40, 17:20, 17:50, 19:00, 20:30, 21:00, 23:00, 00:10). There
    is no placeholder field in the payload to detect: the only difference between
    the placeholder and the truth is that the provider sent the truth LATER. So
    the tie rule is not conservative here — it is the thing that makes the
    placeholder permanent, and every downstream clock reads it as a start.

    It is scoped to identity, not merely to source. ``incoming_source`` must EQUAL
    ``current_source``: a provider revising the value it itself wrote is a
    revision, whereas a different provider arriving at parity is still two
    authorities and still loses. And an unknown source cannot revise — it has no
    established authority to correct (same reason it cannot outrank).

    This does not widen absorption by one row. Step 1 is exact-id and was never
    the absorber; ``ODDS_LISTING_IS_NOT_A_DEREFERENCE`` closed that route through
    the ±28h structured matcher and is untouched here. Nor does it override the
    #46 inversion guard in ``apply_authorized_commence_time``, which still
    refuses to move a completed event's start past its own ``completed_at``.

    ── The third clause: one provider's WRONG FIELD, corrected (#6073 rung 2) ──

    See :func:`polymarket_venue_corrects_its_own_listing`. Unlike the two rules
    above it is DIRECTIONAL — Gamma's fixture instant may replace Gamma's listing
    stamp and never the reverse — which is exactly why it is its own named
    predicate rather than a rank bump or a widening of ``same_record_revision``.
    """
    incoming = _SOURCE_PRIORITY.get(incoming_source or "", 0)
    current = _SOURCE_PRIORITY.get(current_source or "", 0)
    if incoming > current:
        return (True, "ok")
    if (
        same_record_revision
        and incoming_source
        and incoming_source == current_source
        and incoming_source in _SOURCE_PRIORITY
    ):
        return (True, f"revision: {incoming_source} correcting its own record")
    if polymarket_venue_corrects_its_own_listing(current_source, incoming_source):
        return (True, "revision: polymarket's fixture instant over its listing stamp")
    if polymarket_venue_corrects_a_kalshi_expiration(current_source, incoming_source):
        return (True, "correction: polymarket's fixture instant over kalshi's expiration")
    if kalshi_ticker_time_corrects_a_kalshi_expiration(current_source, incoming_source):
        return (True, "correction: kalshi's ticker start over kalshi's expiration")
    return (
        False,
        f"priority: {incoming_source or '<none>'}({incoming}) does not outrank "
        f"{current_source or '<none>'}({current})",
    )

# Time window for structured matching (±28 hours covers Kalshi settlement
# dates that are 24h off from game start, and UTC/local date boundary issues)
_MATCH_WINDOW = timedelta(hours=28)  # Wide enough for cross-source date disagreements (Kalshi settlement vs game start)

# Maximum retries on IntegrityError (race condition between concurrent tasks)
_MAX_RETRIES = 2

# Max structured-match candidates scanned per lookup (#1085). The old value (30)
# silently truncated the candidate set: prediction-market auto-creates that fall
# back to a batch-shared ``now`` commence_time (gotcha #14 — no real game time on
# the market) collapse EVERY same-day, same-sport event onto one identical
# timestamp, so the ±28h window can hold a full day's slate. NCAA baseball hit
# 177 events on one timestamp on 2026-07-13; with an un-ordered LIMIT 30 the true
# same-game sibling was usually not among the 30 rows returned, so the structured
# match missed and Step 4 created a duplicate every matching cycle (a treadmill
# the 30-min merge task could never drain). We now ORDER BY time-proximity (so the
# real siblings, which share the collapsed timestamp, sort first) AND raise the
# cap well above any realistic single-sport-day count so the sibling is always in
# the scanned set. names_match still guards the final decision, so a larger set
# can only surface true matches, never invent false ones.
_STRUCTURED_MATCH_CANDIDATE_LIMIT = 500


# Provenance tags written to ``Event.event_tags`` on the create path (ruling 048).
# Namespaced to match the existing tag convention ("sport:basketball", "tier:1").
# These make a created row a REPAIRABLE FACT rather than an anonymous one: the
# unanchored tag is what the duplicate meter counts and what reconciliation looks
# for once an id finally arrives.
_TAG_UNANCHORED = "provenance:unanchored"


# ── The Odds listing is not a dereference (#1989) ───────────────────────────
#
# Cite this at every Odds API ingestion call site. It is a named ``False`` and
# not a bare literal because the bare literal is what got flipped: all four
# Odds call sites passed ``schedule_derived=True`` on the argument that "id and
# teams arrive together in one Odds API schedule record". That sentence is true
# and it is not arm B.
#
# Arm B is a DEREFERENCE — the provider was handed an id and asked "what game is
# this?", and answered. The Odds ``/v4/sports/{sport}/odds`` response is a
# LISTING: we asked by SPORT, and the id is the primary key of a row whose other
# columns are the teams and the date. Co-arrival is not dereference, and the
# proof is that the flag was then true of every record the provider has ever
# emitted — #1946's shape, a flag that is always true is not a gate.
#
# The decisive argument is not conservatism, though. It is that arm B's own
# authority argues AGAINST absorbing here. Arm B says: trust these teams and
# this date, because the provider vouches for them. But the provider ALSO
# vouches that its id ``c0a1041457ba…`` and its id ``f7e02d88c3c8…`` are two
# different games. Using a provider's authority to merge two rows that the same
# provider distinguishes is self-contradictory. Arm B exists for the CROSS-source
# join — an ESPN claim finding the row Odds API created — and applied
# intra-source it is incoherent.
#
# Measured on the live MLB slate, 2026-08-18 (22 records, read-only replay of
# the matcher's own predicate): 6 resolved at Step 1 on their own id, and all 16
# remaining absorbed onto a row that ALREADY HELD A DIFFERENT odds_api id.
# ZERO were the legitimate no-id cross-source join. Arm B was doing no
# legitimate work on this path at all; it was 100% absorber.
#
# Specimen, end to end: event 15199901 holds ``espn_id=401816572``, which ESPN
# dates 2026-08-18T22:40Z STATUS_FINAL. Its ``commence_time`` had been dragged to
# 2026-08-19T16:35Z — which is a DIFFERENT game, ESPN ``401816587``,
# STATUS_SCHEDULED — and its status set to ``live``. So a finished Tuesday game
# sat at Wednesday's first pitch wearing Wednesday's clock and a live badge,
# while the real Wednesday game had no row in production at all.
#
# Step 1 is untouched: a claim whose id is already on a row still finds it with
# no window and no names. Repeat polls are unaffected. What stops is a NEW id
# reaching the ±28h matcher, which is the only way the absorption happened.
ODDS_LISTING_IS_NOT_A_DEREFERENCE = False


# ── The StatPal listing is not a dereference either (#1989, queue 374) ──────
#
# The same defect as the Odds sites, on a second provider, and it is the reason
# the Odds fix alone did not restore the slate. Cite this at both StatPal
# ingestion call sites.
#
# What was there: ``schedule_derived=bool(fixture.fixture_id)``. That is true
# whenever a fixture carries an id — i.e. always, for MLB — so it is #1946's
# shape again: a flag that is always true is not a gate. And the record it was
# asserted on is a LISTING. ``:186`` reads ``get_fixtures(sport)`` and ``:342``
# reads ``get_live_scores(sport)``; both ask by SPORT and get rows back. Neither
# hands the provider an id and asks "what game is this?", which is the only
# thing arm B is for.
#
# Measured (queue 373 item 3, read-only replay of the real matcher's predicate
# against production MLB rows 2026-08-17 → 2026-08-28):
#
#   :186 season-schedule, population 94 — 40 step-1 hits, 54 window absorptions,
#        54/54 onto a row ALREADY HOLDING A DIFFERENT statpal fixture id.
#   :342 livescores,      population  8 —  0 step-1 hits,  8 window absorptions,
#         8/8 likewise.
#
# 62 of 62. Arm B was doing ZERO legitimate work on this path; it was 100%
# absorber. Unanchored, the same populations produce 54 and 8 CREATEs and no
# absorptions.
#
# ``:342`` is the more dangerous of the two BECAUSE of its own pre-check. It
# skips any event matching on exact team names within ±6h, which removes the
# same-game case and leaves only the wrong-game band: the eight survivors sit at
# +21.92h, −24.00h, +4.00h, −24.00h, +22.00h, −20.00h, −20.00h, −20.00h — the
# ±28h annulus, i.e. the adjacent game in the series. A narrower population that
# is ENTIRELY wrong beats a wider one that is mostly right.
#
# The two absorbers fed each other, and that is the specimen. Event 15199901
# holds statpal fixture ``355284`` (Tigers @ Pirates 2026-08-18T22:40Z) but its
# ``commence_time`` was dragged to 2026-08-19T16:35Z by the Odds absorber — a
# DIFFERENT game, fixture ``355299``. StatPal then found that row at dt=+0.00h
# and absorbed it, writing its second id on top. So a dt≈0.00h reading here is
# not evidence of a same-game match; it is evidence that a previous absorption
# already completed.
#
# Cost of leaving it, measured in production 2026-08-19T14:35Z with the Odds
# half already deployed: ESPN's Aug-19 MLB slate is 15 games, all scheduled. We
# held 6 correct rows — the six created 21 minutes after v3856, unabsorbed,
# which is the Odds fix working — plus 8 Aug-18 rows dragged +24h onto Aug-19
# clock slots, four of them flying ``live`` with a finished score (one 22-0) on
# a game that had not started. 7 of the 9 missing Aug-19 games map one-to-one
# onto a dragged row carrying the SAME two clubs inside ±28h.
#
# Step 1 is untouched, exactly as for Odds: a claim whose fixture id is already
# on a row still finds it with no window and no names, so repeat polls are
# unaffected. What stops is a NEW fixture id reaching the ±28h matcher.
STATPAL_LISTING_IS_NOT_A_DEREFERENCE = False


def _tag_source(source: str) -> str:
    return f"provenance:source:{source}"


@dataclass
class EventClaim:
    """A source's claim on an event — its external ID for this source."""
    source: str      # "odds_api", "statpal", "espn", "kalshi", "polymarket"
    source_id: str   # The external ID from that source

    # Ruling 048 arm B. TRUE only when this claim's ``source_id`` was dereferenced
    # against its OWN provider's schedule to produce the team names and
    # commence_time on this identity — i.e. the provider was asked "what game is
    # id X?" and answered. FALSE when the teams were parsed out of a market name,
    # a ticker, or any other label (ruling 042), and FALSE when the id itself was
    # synthesized from those labels.
    #
    # Defaults to FALSE deliberately: the conservative reading absorbs less, and a
    # caller that has not thought about provenance must not silently get the
    # absorbing behaviour. Adding a caller is the moment to answer this question.
    schedule_derived: bool = False

    # The PROVIDER's own id, when ``source_id`` above is something we synthesized.
    #
    # This exists because of a defect caught while wiring #2213's Step 2. The
    # prediction-market call site builds ``source_id`` as
    # ``f"pm_{market.source}_{market.external_id}"`` — a synthetic, prefixed
    # string. Kalshi and Polymarket have no id column on ``events``, so Step 1
    # ignores it and ``_attach_claim`` ignores it, which is why nobody noticed it
    # was not the provider's id: it had no reader.
    #
    # The anchor channel IS that reader, and it is the one place where the
    # distinction is load-bearing. ``kalshi_anchor_key("pm_kalshi_KXMLBGAME-...")``
    # cannot find a game token in a prefixed string, so it degrades to
    # ``id_kind='market'`` — recorded, and permanently unable to anchor. The rail
    # would have looked correct, passed every test, written rows, and resolved
    # nothing.
    #
    # Set this at any call site whose ``source_id`` is not verbatim what the
    # provider calls the thing. Leave it None when it is.
    provider_id: Optional[str] = None

    @property
    def anchor_source_id(self) -> Optional[str]:
        """The id an anchor key must be built from — the provider's, never ours."""
        return self.provider_id or self.source_id


@dataclass
class EventIdentity:
    """The structured data needed to find or create an event."""
    sport_key: str           # e.g., "basketball_nba"
    home_team_name: str
    away_team_name: str
    commence_time: datetime  # timezone-aware UTC
    claim: EventClaim

    # Optional enrichment
    commence_time_source: Optional[str] = None  # "odds_api", "espn", "statpal"
    status: Optional[str] = None  # "scheduled" or "live"
    # #8841: ``commence_time`` is a date-only placeholder (ESPN ``timeValid=false``
    # — midnight Eastern), good for matching and for minting a row, never for
    # overwriting the clock of a row that already has one.
    commence_time_is_placeholder: bool = False
    # #9216: Step 3 may bind this claim ONLY to a row that could be this very
    # game — within ``SAME_GAME_MAX_SEPARATION`` of its start (the doubleheader
    # bound, 12h) and holding no DIFFERENT id for the claim's own provider.
    # Without it, the ±28h window hands a Game 2 claim the Game 1 row a day
    # earlier whenever Game 2 has no row yet — the case a pass that creates
    # games days ahead exists for — and ESPN's rank would move Game 1's start
    # onto Game 2's. No match then means CREATE. Default False: every existing
    # caller keeps the matcher it has.
    same_game_only: bool = False


async def find_or_create_event(
    session: AsyncSession,
    identity: EventIdentity,
) -> tuple[Event, bool]:
    """Find an existing event or create a new one. Returns (event, was_created).

    Thread-safe via optimistic locking with retry on IntegrityError.
    """
    for attempt in range(_MAX_RETRIES + 1):
        try:
            # Resolve sport_key to sport_id
            sport_id = await _resolve_sport_id(session, identity.sport_key)
            if not sport_id:
                raise ValueError(f"Unknown sport key: {identity.sport_key}")

            # Steps 1-3: Try to find existing event
            event, also_matched = await _find_existing(session, identity, sport_id)
            if event:
                # BEFORE `_attach_claim`, not after (CERT-671 follow-up
                # `Q066B-PREATTACH-REVISION-PROVENANCE`). `_attach_claim` writes
                # this claim's id into a previously-EMPTY column, so asking
                # afterwards makes a claim that reached this row by anchor or by
                # structured match indistinguishable from one that was already
                # bound to it — a FRESH ATTACHMENT would read as a revision and
                # take a write it never earned. The Odds listing path cannot
                # reach structured matching today
                # (`ODDS_LISTING_IS_NOT_A_DEREFERENCE`), so this is a trap for the
                # next caller rather than a live defect; it is closed by ordering
                # rather than by a comment telling people to be careful.
                same_record = claim_is_same_record(event, identity.claim)
                attached_new = _attach_claim(
                    event, identity.claim,
                    espn_id_is_held=await _espn_claim_id_is_held(
                        session, identity.claim, event
                    ),
                )
                prior_home_placeholder = is_placeholder(event.home_team_name)
                prior_away_placeholder = is_placeholder(event.away_team_name)
                _update_fields_by_priority(
                    event, identity, same_record=same_record,
                )
                home_filled = (
                    prior_home_placeholder
                    and not is_placeholder(event.home_team_name)
                    and bool((event.home_team_name or "").strip())
                )
                away_filled = (
                    prior_away_placeholder
                    and not is_placeholder(event.away_team_name)
                    and bool((event.away_team_name or "").strip())
                )
                if home_filled or away_filled:
                    # Keep #1918 row_name <-> FK aligned when replacing a
                    # placeholder side (e.g. away_team_id pointing at 'TBD').
                    from app.utils.event_team_linking import resolve_team_ids_for_new_event

                    resolved_home_id, resolved_away_id = await resolve_team_ids_for_new_event(
                        session,
                        sport_id=sport_id,
                        home_team_name=event.home_team_name,
                        away_team_name=event.away_team_name,
                        source=f"event_registry:{identity.claim.source}",
                    )
                    if home_filled:
                        event.home_team_id = resolved_home_id
                    if away_filled:
                        event.away_team_id = resolved_away_id
                await session.flush()
                if (
                    same_record
                    and not also_matched
                    and identity.claim.schedule_derived
                    and (home_filled or away_filled)
                    and not is_placeholder(event.home_team_name)
                    and not is_placeholder(event.away_team_name)
                    and event.commence_time is not None
                ):
                    # #16899: A Step-1 TBD -> real fill (e.g. ESPN naming an
                    # existing bowl placeholder) now knows both real teams;
                    # scan for matching siblings so `_record_proven_duplicates`
                    # can tag any bare duplicate row instead of orphaning it.
                    filled_siblings = await _structured_matches(
                        session,
                        sport_id,
                        event.home_team_name,
                        event.away_team_name,
                        event.commence_time,
                        claim=identity.claim,
                        same_game_only=identity.same_game_only,
                    )
                    also_matched = [c for c in filled_siblings if c.id != event.id]
                # A correspondence is established when a previously-empty column
                # just took this id, or when the provider has no column that
                # could ever have held it. Anything else is a repeat poll and
                # writes nothing (#2213).
                #
                # The column-less providers are re-offered every time rather
                # than tracked: arriving via their own anchor makes the write a
                # CONFIRMED no-op, and one `ON CONFLICT DO NOTHING` on the
                # 15-minute prediction-market matcher is cheaper than threading
                # "how did we get here" through the cascade's return type.
                await _record_claim_anchor(
                    session, event, identity, sport_id,
                    established=(
                        attached_new
                        or identity.claim.source in _SOURCES_WITHOUT_ID_COLUMN
                    ),
                )
                # #2263: the same fixture resolved onto other rows too. Record
                # the ones that survive `_proven_duplicates`, which fires only on
                # the Step 3 path and only on a genuine multi-match — for every
                # other outcome `also_matched` is empty and this is a no-op.
                await _record_proven_duplicates(
                    session, event, also_matched, identity
                )
                return event, False

            # #210 / gotcha #32: never CREATE a teamless placeholder event. A
            # mislinked prediction-market prop (e.g. a World Cup corner/round
            # market) can arrive with blank team names; fabricating an event for
            # it spawns the teamless phantom rows the WC concept page then has to
            # filter out at render time (#209 Item 3's _match_is_real). Refuse the
            # CREATE — the prediction-market auto-create caller catches ValueError
            # and skips linking. Steps 1-3 above may still ATTACH such a claim to
            # a REAL event by source id; only fabrication of a new teamless row is
            # blocked here.
            if (
                not (identity.home_team_name or "").strip()
                or not (identity.away_team_name or "").strip()
            ):
                raise ValueError(
                    "refusing to create teamless event "
                    f"(home={identity.home_team_name!r} away={identity.away_team_name!r}, "
                    f"source={identity.claim.source})"
                )

            # Step 4: Create new event
            status = identity.status or "scheduled"
            # Ruling 048: record the claim's provenance ON the created row. A row
            # that says where it came from is repairable; an anonymous one is not.
            # The unanchored tag is the declared cost made countable — it is what
            # the duplicate meter reads and what reconciliation drains against.
            tags = [_tag_source(identity.claim.source)]
            if not identity.claim.schedule_derived:
                tags.append(_TAG_UNANCHORED)

            from app.utils.event_team_linking import resolve_team_ids_for_new_event

            home_team_id, away_team_id = await resolve_team_ids_for_new_event(
                session,
                sport_id=sport_id,
                home_team_name=identity.home_team_name,
                away_team_name=identity.away_team_name,
                source=f"event_registry:{identity.claim.source}",
            )

            event = Event(
                sport_id=sport_id,
                home_team_name=identity.home_team_name,
                away_team_name=identity.away_team_name,
                home_team_id=home_team_id,
                away_team_id=away_team_id,
                commence_time=identity.commence_time,
                commence_time_source=identity.commence_time_source or identity.claim.source,
                status=status,
                event_tags=tags,
            )
            # The CREATE path reaches the same arm, and it is the one #2017
            # photographed: "the duplicate is BORN carrying the collision".
            # `event` is unflushed and has no id, so nothing is excluded.
            _attach_claim(
                event, identity.claim,
                espn_id_is_held=await _espn_claim_id_is_held(
                    session, identity.claim, None
                ),
            )
            session.add(event)
            await session.flush()

            # A created row is always a new correspondence. Recording it here is
            # what stops the NEXT claim carrying the same provider id from
            # creating a third row — the failure mode #2213 is a photograph of.
            await _record_claim_anchor(
                session, event, identity, sport_id, established=True
            )

            logger.info(
                "Created event %d: %s vs %s (%s, %s) [source=%s anchored=%s]",
                event.id, identity.home_team_name, identity.away_team_name,
                identity.sport_key, identity.commence_time.isoformat(),
                identity.claim.source, identity.claim.schedule_derived,
            )
            return event, True

        except IntegrityError:
            await session.rollback()
            if attempt < _MAX_RETRIES:
                logger.info(
                    "IntegrityError on event creation (attempt %d), retrying: %s vs %s",
                    attempt + 1, identity.home_team_name, identity.away_team_name,
                )
                continue
            raise


async def _find_existing(
    session: AsyncSession,
    identity: EventIdentity,
    sport_id: int,
) -> tuple[Optional[Event], list[Event]]:
    """Find an existing event via the 3-step cascade.

    Returns ``(event, also_matched)``. ``also_matched`` is the Step 3 runners-up
    — other rows this claim's fixture resolved onto — and is EMPTY for every
    other outcome, because only Step 3 looks at more than one row. It is
    evidence, not a second answer: the caller binds to ``event`` and to nothing
    else (#2263).
    """

    # Step 1: Exact source ID lookup, inside the claim's own sport (D55, #2879).
    event = await _find_by_source_id(session, identity.claim, sport_id)
    if event:
        return event, []

    # Step 2: Cross-source ID — the anchor channel (#2213, queue 413).
    #
    # This step used to read "implicit — Step 3 will find it by sport+date+teams".
    # Ruling 048 closed Step 3 to unanchored claims and nothing replaced that
    # sentence, so Step 2 has been ABSENT rather than implicit ever since. For
    # Kalshi and Polymarket it was never implicit even before 048: they have no
    # id column on `events` at all, so Step 1 returns None unconditionally and
    # 99.61% of rows measured `NO_ANCHOR_CHANNEL`.
    #
    # This is ruling 048 ARM A — a SHARED id — read out of `event_provider_anchors`
    # instead of out of one of the three id columns that happen to exist. It is
    # not a new absorption power and it is deliberately NOT gated on
    # `schedule_derived`: Step 1 absorbs on a shared id today without that flag,
    # and requiring it here would make the table stricter than the column for no
    # reason. What keeps this honest is upstream, in `provider_anchor_keys`:
    # only `id_kind='game'` is ever consulted, every `source_id` is
    # namespace-qualified, and an unrecognised namespace yields no key at all.
    anchored_event = await _find_by_anchor(session, identity, sport_id)
    if anchored_event:
        return anchored_event, []

    # Step 3: Structured match — sport + date + teams.
    #
    # RULING 048 GATE. Reachable only for an id-anchored claim (arm B — the claim's
    # id dereferences via its own provider's schedule to the teams and date being
    # matched). An unanchored claim does not reach the matcher at all; it returns
    # None here and the caller CREATES. This is a gate on REACHABILITY rather than
    # a refusal inside the matcher, because a refusal is a behaviour that the next
    # patch can tune, and five rounds of tuning is what this ruling ended.
    if not identity.claim.schedule_derived:
        logger.debug(
            "Ruling 048: skipping structured match for unanchored %s claim "
            "(%s vs %s @ %s) — will create with provenance",
            identity.claim.source, identity.home_team_name,
            identity.away_team_name, identity.commence_time.isoformat(),
        )
        return None, []

    matches = await _structured_matches(
        session, sport_id,
        identity.home_team_name, identity.away_team_name,
        identity.commence_time,
        claim=identity.claim,
        same_game_only=identity.same_game_only,
    )
    if matches:
        return matches[0], list(matches[1:])

    return None, []


async def _find_by_source_id(
    session: AsyncSession,
    claim: EventClaim,
    sport_id: int,
) -> Optional[Event]:
    """Step 1: Find event by this source's specific ID column.

    ``sport_id`` is REQUIRED, not defaulted. D55 (#2879) says an id is only an id
    inside its sport, and a caller that may omit the sport is the same dishonest
    bridge the qualified anchor key at Step 2 was built to remove: it would get
    the old global lookup back by forgetting an argument.

    Only the StatPal column is sport-scoped. ESPN ids and the odds_api
    `external_id` are single global id spaces — the same token never names two
    games — so scoping them would buy nothing and would turn a mis-sported row
    into a silent second create. StatPal issues its fixture tokens PER SPORT, so
    a 6-digit MLB fixture and a 6-digit NFL fixture collide on sight.
    """
    if claim.source == "odds_api":
        result = await session.execute(
            select(Event).where(Event.external_id == claim.source_id)
        )
    elif claim.source == "statpal":
        return await _find_statpal_row_in_sport(session, claim, sport_id)
    elif claim.source == "espn":
        result = await session.execute(
            select(Event).where(Event.espn_id == claim.source_id)
        )
    else:
        # Kalshi/Polymarket don't have direct ID columns on events
        return None

    return result.scalar_one_or_none()


async def _find_statpal_row_in_sport(
    session: AsyncSession,
    claim: EventClaim,
    sport_id: int,
) -> Optional[Event]:
    """The StatPal arm of Step 1, scoped to the claim's own sport (D55, #2879).

    CERT-853 blocked the sport-qualified anchor key because qualifying Step 2
    left Step 1 answering first and answering globally: an NFL claim for StatPal
    fixture `280445` returned the MLB event of the same token before the
    qualified key was ever consulted. Ordering does not cure that — Step 1 has to
    know the sport.

    The rows are fetched once and compared here rather than filtered in SQL, for
    two reasons. It is the refusal shape `find_event_by_anchor` already uses for
    exactly this collision, so Step 1 and Step 2 report a cross-sport id the same
    way; and it lets the refusal WARN. D55 requires a collision to raise or tag
    and never to silently no-op, and a `WHERE sport_id = :x` would have made the
    MLB row simply invisible. It also retires a latent crash: once NFL rows carry
    StatPal ids, an unscoped `scalar_one_or_none()` over a colliding token raises
    `MultipleResultsFound` on the registry's hot path.
    """
    rows = (
        (
            await session.execute(
                select(Event).where(Event.statpal_fixture_id == claim.source_id)
            )
        )
        .scalars()
        .all()
    )

    for row in rows:
        if row.sport_id == sport_id:
            return row

    if rows:
        logger.warning(
            "D55/#2879: statpal fixture %r is carried by event(s) %s in sport(s) "
            "%s, but the claim is sport %s — refusing the cross-sport absorption "
            "at Step 1",
            claim.source_id,
            sorted(row.id for row in rows),
            sorted({row.sport_id for row in rows}),
            sport_id,
        )

    return None


#: Providers with no id column on `events`. For these the anchor channel is not
#: an optimisation — it is the ONLY route to a prior row, which is why they made
#: up 99.61% of the `NO_ANCHOR_CHANNEL` population (kalshi 73,678, polymarket
#: 503, measured 2026-08-20).
_SOURCES_WITHOUT_ID_COLUMN = frozenset({"kalshi", "polymarket"})


async def _find_by_anchor(
    session: AsyncSession,
    identity: EventIdentity,
    sport_id: int,
) -> Optional[Event]:
    """Step 2: does some row already carry this provider id in the channel?"""
    key = anchor_key_for_claim(
        identity.claim.source,
        identity.claim.anchor_source_id,
        sport_key=identity.sport_key,
    )
    event_id = await find_event_by_anchor(
        session, key, expected_sport_id=sport_id
    )
    if event_id is None:
        return None

    event = (
        await session.execute(select(Event).where(Event.id == event_id))
    ).scalar_one_or_none()

    if event is None:
        # The anchor names a row that no longer exists. The FK is ON DELETE
        # CASCADE so this should be unreachable; if it happens, a dangling
        # assertion must not become an absorption target.
        logger.warning(
            "Anchor %s:%s names event %s, which does not exist — treating as a miss",
            key.source, key.source_id, event_id,
        )
        return None

    logger.info(
        "Step 2 anchor hit: %s claim %r resolved to event %s (%s vs %s)",
        identity.claim.source, identity.claim.source_id, event.id,
        identity.home_team_name, identity.away_team_name,
    )
    return event


async def _record_claim_anchor(
    session: AsyncSession,
    event: Event,
    identity: EventIdentity,
    sport_id: int,
    *,
    established: bool,
) -> None:
    """Write the claim's anchor when a correspondence was newly ESTABLISHED.

    ``established`` is the whole cost control. A repeat poll of a claim whose id
    is already on its column establishes nothing, and Tier-1 live polling runs at
    32s — an `INSERT ... ON CONFLICT DO NOTHING` per source per event per cycle
    would be a steady stream of no-op writes bought for no information.

    A ``COLLISION`` here is not an error to swallow. It is the first moment the
    system holds proof, keyed on an id rather than guessed from names and a time
    window, that two rows are one game.
    """
    if not established:
        return

    key = anchor_key_for_claim(
        identity.claim.source,
        identity.claim.anchor_source_id,
        sport_key=identity.sport_key,
    )
    if key is None:
        return

    result = await record_anchor(
        session,
        event_id=event.id,
        key=key,
        claim_context={
            "source": identity.claim.source,
            "schedule_derived": identity.claim.schedule_derived,
            "commence_time_source": identity.commence_time_source,
        },
    )

    if result.outcome != COLLISION or result.canonical_event_id == event.id:
        return

    # Re-run the Step 2 read to establish that the incumbent is in THIS sport.
    # A cross-sport hit is a data defect that `find_event_by_anchor` already
    # logged and refused; tagging on it would record a duplicate relationship
    # between two rows that are not the same game. One extra query, on a path
    # that fires only on a genuine conflict.
    same_sport_canonical = await find_event_by_anchor(
        session, key, expected_sport_id=sport_id
    )
    if same_sport_canonical != result.canonical_event_id:
        return

    await _tag_duplicate_of(session, event.id, result.canonical_event_id)


async def _tag_duplicate_of(
    session: AsyncSession, event_id: int, canonical_event_id: int
) -> None:
    """Record `event_id` as a proven duplicate of `canonical_event_id`.

    Written with Core SQL against the row rather than by mutating
    ``Event.event_tags`` in memory. ``event_tags`` is JSONB, and gotcha #4 is
    that a JSONB ORM assignment can silently fail to persist; gotcha #5 is that
    mixing the two styles in one session is where flush ordering bites. A
    server-side `||` on the column we are not otherwise touching avoids both,
    and the `NOT @>` predicate makes it idempotent in the database rather than
    in a caller's memory.

    This is a LABEL, not a merge. Nothing is deleted, nothing is repointed, and
    both rows stay addressable — the drain that consumes these tags is #1946
    Item 8 and does not exist yet. A tag that outruns its consumer is still the
    right thing to write, because the alternative is that the proof exists only
    in a log line.
    """
    from sqlalchemy import text as _text

    tag = duplicate_tag(canonical_event_id)
    await session.execute(
        _text(
            "UPDATE events SET event_tags = COALESCE(event_tags, '[]'::jsonb) "
            "|| CAST(:tag_array AS jsonb) "
            "WHERE id = :event_id "
            "AND NOT COALESCE(event_tags, '[]'::jsonb) @> CAST(:tag_array AS jsonb)"
        ),
        {"tag_array": f'["{tag}"]', "event_id": event_id},
    )
    logger.warning(
        "Tagged event %s as %s — id-anchored duplicate, proven not guessed (#2213)",
        event_id, tag,
    )


async def _find_by_structured_match(
    session: AsyncSession,
    sport_id: int,
    home_team: str,
    away_team: str,
    commence_time: datetime,
    *,
    claim: EventClaim,
) -> Optional[Event]:
    """Step 3, the winner only — see :func:`_structured_matches` for the rest.

    Kept as the single-answer face of the matcher because every existing caller
    and test wants exactly that. The cascade itself calls
    :func:`_structured_matches`, because the runners-up are evidence (#2263) and
    this signature has nowhere to put them.
    """
    matches = await _structured_matches(
        session, sport_id, home_team, away_team, commence_time, claim=claim
    )
    return matches[0] if matches else None


async def _structured_matches(
    session: AsyncSession,
    sport_id: int,
    home_team: str,
    away_team: str,
    commence_time: datetime,
    *,
    claim: EventClaim,
    same_game_only: bool = False,
    _respelled: bool = False,
) -> list[Event]:
    """Step 3: Find events by sport + date + team names — ID-ANCHORED CLAIMS ONLY.

    Returns EVERY name-matching candidate, closest-in-time first, rather than
    only the winner. The extra rows are not a widening of absorption authority —
    the caller still binds to ``[0]`` and to nothing else. They are the answer to
    a question the matcher has always been able to answer and has always thrown
    away: *did this provider's fixture resolve onto more than one of our rows?*

    #2263: on the 2026-08-29 MLB slate it resolved onto two rows for 10 of 17
    fixtures, and the loser — a bare StatPal twin one minute earlier, no espn_id
    and no sources at all — was discarded here, silently, once, and never
    reconsidered. A duplicate that the one join ruling 048 preserves has already
    proven is not a duplicate anyone should have to re-derive from a census.

    ``claim`` is REQUIRED and keyword-only: this matcher may not be invoked without
    stating whose claim it is acting on, and it raises on an unanchored one. The
    caller-side gate in ``_find_existing`` means that never happens in the data
    path; this assertion is what stops a FUTURE caller from re-opening the id-less
    absorption path by calling the matcher directly (ruling 048).

    Queries events with the same sport_id and commence_time within
    ±_MATCH_WINDOW (28h), then scores each candidate using
    names_match_one_team(): ESPN's South Dakota game is not our South Dakota
    State row (#15647).
    Requires BOTH teams to match (either in normal or swapped home/away
    orientation).

    Uses a PostgreSQL advisory lock to prevent TOCTOU race conditions when
    concurrent workers (ESPN sync on realtime, Odds API on background) both
    call find_or_create_event() for the same game simultaneously.
    """
    if not claim.schedule_derived:
        raise AssertionError(
            "ruling 048: _structured_matches reached with an unanchored "
            f"{claim.source} claim ({claim.source_id!r}). An id-less claim never "
            "absorbs — it creates. Do not add a bypass here; if this provider can "
            "dereference its id against its own schedule, set schedule_derived on "
            "the claim at the call site instead."
        )

    from sqlalchemy import text as _text
    lock_key = hash((sport_id, commence_time.date().isoformat())) & 0x7FFFFFFF
    await session.execute(_text(f"SELECT pg_advisory_xact_lock({lock_key})"))

    candidates_result = await session.execute(
        select(Event).where(
            Event.sport_id == sport_id,
            Event.commence_time.between(
                commence_time - _MATCH_WINDOW,
                commence_time + _MATCH_WINDOW,
            ),
            Event.status.in_(["scheduled", "live", "completed", "closed"]),
        )
        # #1085: order closest-in-time first so the true same-game sibling — which
        # shares this event's (often collapsed) commence_time — is always retained
        # even when the cap binds; then take a generous slice (see the constant).
        .order_by(
            func.abs(func.extract("epoch", Event.commence_time - commence_time))
        )
        .limit(_STRUCTURED_MATCH_CANDIDATE_LIMIT)
    )
    candidates = candidates_result.scalars().all()

    # Score all name-matching candidates, closest by time first.
    # This handles doubleheaders: Game 1 at 1 PM and Game 2 at 7 PM both
    # match by team names, but the closer one wins — and, since #2263, the
    # further one is RETURNED rather than dropped, so the caller can see that a
    # second row answered and decide what that means. Deciding is the caller's
    # job precisely because "another row matched" and "another row is the same
    # game" are different claims: the doubleheader is the case where they come
    # apart, and `_proven_duplicates` is where that distinction is drawn.
    matches = []
    for candidate in candidates:
        matched = False
        # Normal orientation
        if (names_match_one_team(home_team, candidate.home_team_name) and
                names_match_one_team(away_team, candidate.away_team_name)):
            matched = True
        # Swapped orientation
        elif (names_match_one_team(home_team, candidate.away_team_name) and
                names_match_one_team(away_team, candidate.home_team_name)):
            matched = True

        if matched and same_game_only and not _could_be_this_game(
            candidate, commence_time, claim
        ):
            matched = False

        if matched:
            time_diff = abs((commence_time - candidate.commence_time).total_seconds())
            matches.append((time_diff, candidate))

    matches.sort(key=lambda x: x[0])
    if not matches and not _respelled:
        # #15983: ESPN prints "Long Island University Sharks", the sportsbook feed "LIU
        # Sharks", and the check above reads two schools. Only when the names as given
        # found nothing, only for the listed colleges, and under every rule above: the
        # claim's id, the clock, both teams.
        for home, away in other_college_names(home_team, away_team):
            found = await _structured_matches(
                session, sport_id, home, away, commence_time,
                claim=claim, same_game_only=same_game_only, _respelled=True,
            )
            if found:
                return found

        # #16899: One-sided placeholder reconciliation (e.g. "TBD @ Utah Utes"
        # once an id-anchored schedule claim names "Miami Hurricanes @ Utah Utes").
        # Only when exact both-teams matching (including college aliases) found
        # nothing, only for scheduled rows with exactly one placeholder side,
        # always gated by `_could_be_this_game`, and only when the candidate is
        # unique so we never guess across ambiguous multi-TBD slots.
        if (
            (home_team or "").strip()
            and (away_team or "").strip()
            and not is_placeholder(home_team)
            and not is_placeholder(away_team)
        ):
            placeholder_matches = [
                candidate
                for candidate in candidates
                if candidate.status == "scheduled"
                and _match_one_sided_placeholder(candidate, home_team, away_team) is not None
                and _could_be_this_game(candidate, commence_time, claim)
                and not _placeholder_owned_by_other_schedule_source(candidate, claim)
            ]
            if len(placeholder_matches) == 1:
                return placeholder_matches
    return [candidate for _, candidate in matches]


def _match_one_sided_placeholder(
    candidate: Event,
    home_team: str,
    away_team: str,
) -> Optional[bool]:
    """Return False (normal), True (swapped), or None if not a one-sided TBD match.

    Matches only when the incoming claim names two real teams and the candidate
    row has exactly one placeholder side (``is_placeholder`` from
    ``authority_agreement``) whose known real side matches the corresponding
    incoming team via ``names_match_one_team``.
    """
    if (
        not (home_team or "").strip()
        or not (away_team or "").strip()
        or is_placeholder(home_team)
        or is_placeholder(away_team)
    ):
        return None
    cand_home_ph = is_placeholder(candidate.home_team_name)
    cand_away_ph = is_placeholder(candidate.away_team_name)
    if cand_home_ph == cand_away_ph:
        # Either neither side is a placeholder (handled by exact both-teams match)
        # or both sides are placeholders (no real club anchors which game this is).
        return None
    if cand_home_ph:
        if names_match_one_team(away_team, candidate.away_team_name):
            return False
        if names_match_one_team(home_team, candidate.away_team_name):
            return True
        return None
    if names_match_one_team(home_team, candidate.home_team_name):
        return False
    if names_match_one_team(away_team, candidate.home_team_name):
        return True
    return None


def _placeholder_owned_by_other_schedule_source(
    candidate: Event, claim: EventClaim
) -> bool:
    """Refuse to let a lower-ranked schedule source fill a one-sided placeholder
    already owned by a higher-ranked authority's id (#16899).

    Without this guard, a StatPal claim for a competing bracket possibility
    (e.g. Tennessee @ Notre Dame) can fill ESPN's TBD @ Notre Dame row and
    inherit ESPN's game id before the first-round game decides the real team.
    """
    if claim.source != "espn" and _claim_id_value(candidate, "espn") is not None:
        return True
    if claim.source == "odds_api" and _claim_id_value(candidate, "statpal") is not None:
        return True
    return False


def _could_be_this_game(
    candidate: Event, commence_time: datetime, claim: EventClaim
) -> bool:
    """``EventIdentity.same_game_only``'s test for one name-matched row (#9216).

    Two refusals, each a fact the provider or the calendar already states:

    * **Another game of this provider's.** The row holds a different id for the
      claim's source. The provider distinguishes the two, which is
      ``_proven_duplicates`` clause 3 and the argument in
      ``ODDS_LISTING_IS_NOT_A_DEREFERENCE``.
    * **Another day.** ``pair_verdict`` is not SAME — farther than the
      doubleheader bound. Consecutive games of a series sit ~24h apart, inside
      the matcher's 28h window. UNKNOWN (no time on the row) refuses too.
    """
    held = _claim_id_value(candidate, claim.source)
    if held is not None and held != claim.source_id:
        return False
    return pair_verdict(candidate.commence_time, commence_time) is Pairing.SAME


#: How far apart two rows may sit and still be the SAME fixture written twice.
#:
#: This is the constant that separates #2263's twin from a doubleheader, so it
#: is set from both sides rather than from taste:
#:
#: * The twin, measured. Every one of the 10 pairs on the 2026-08-29 MLB slate
#:   is exactly ONE MINUTE apart — the two writers disagree about the published
#:   minute, and nothing else. The whole observed population is at 60s.
#: * The doubleheader, from the schedule. Two games between the same clubs on
#:   one day are separated by a full game plus a turnaround: MLB's traditional
#:   doubleheader starts game two ~30 minutes after game one ENDS, and a split
#:   doubleheader is ticketed as two sessions hours apart. There is no format in
#:   which two real same-pair fixtures start within half an hour of each other.
#:
#: 30 minutes therefore sits ~30x above the defect and far below the nearest
#: legitimate case. It is deliberately NOT tuned to the observed 60s: a bound
#: that only just covers today's specimen fails silently the first time a writer
#: disagrees by two minutes instead of one.
#:
#: THE FALSIFIER: if a real doubleheader is ever tagged by this, the bound is
#: wrong and must be argued down from the schedule, not nudged. The guard test
#: `test_a_doubleheader_partner_is_never_a_proven_duplicate` is what would catch
#: it before production does.
_SAME_FIXTURE_MAX_SEPARATION = timedelta(minutes=30)


def _claim_id_value(event: Event, source: str) -> Optional[str]:
    """The id `event` holds for `source`, or None when it holds none.

    Reads the map `provider_anchor_keys` already publishes rather than
    restating it. A private copy here would be a second list of which column
    belongs to which provider, and the failure mode of the two disagreeing is
    silent: this function would answer None for a row that IS bound, every
    runner-up would look unbound, and the guard would start over-tagging.
    """
    column = SCALAR_DERIVED_ID_COLUMNS.get(source)
    if not column:
        return None
    # `__dict__.get`, not `getattr`: this runs inside the registry's sync
    # section and an unloaded attribute would trigger a lazy load there.
    return event.__dict__.get(column)


#: The columns `_has_substance` needs in order to answer at all.
_SUBSTANCE_COLUMNS = ("home_score", "away_score", "win_probability_sources")


def _has_substance(event: Event) -> bool:
    """Does this row carry anything a user could read off it?

    A score, or a probability from any source. Deliberately NOT "has a team id"
    or "has a name" — those are identity, and every row has them.

    FAILS CLOSED, and that is the whole reason this is not two inline `or`s.
    The read is `__dict__.get` rather than `getattr` because a `getattr` on an
    expired attribute triggers a lazy load in a sync context (memory:
    feedback_orm_lazy_load) — but `__dict__.get` on an attribute that is merely
    NOT LOADED returns None, which is indistinguishable from "the column is
    genuinely empty". Those two answers point opposite ways: an empty column
    means TAG, and an unloaded one means WE DO NOT KNOW.

    On today's path they are always loaded — the candidates come from a
    `select(Event)` a few statements earlier in the same transaction, and only a
    commit or a rollback expires them. So this branch is unreachable now and is
    here for the refactor that moves the load: if the attribute is missing, this
    says "has substance", the caller declines to tag, and the duplicate survives
    to be caught tomorrow. The other failure — quietly reading unloaded as empty
    — drops a real game off the product, and nothing would report it.
    """
    loaded = event.__dict__
    if any(column not in loaded for column in _SUBSTANCE_COLUMNS):
        logger.warning(
            "Event %s was not fully loaded when judged for #2263 duplication "
            "(missing %s) — treating it as substantial so it is NOT tagged",
            loaded.get("id"),
            [c for c in _SUBSTANCE_COLUMNS if c not in loaded],
        )
        return True

    if loaded["home_score"] is not None:
        return True
    if loaded["away_score"] is not None:
        return True
    return bool(loaded["win_probability_sources"])


def _proven_duplicates(
    winner: Event,
    also_matched: list[Event],
    claim: EventClaim,
) -> list[Event]:
    """Which runners-up are the SAME GAME as `winner`, provably.

    Pure, and separate from the write for that reason: this is the judgement,
    and a judgement that can only be exercised against a database is a judgement
    nobody can read.

    "The matcher returned it" is NOT the standard. The matcher's job is to pick a
    winner, and it will happily return the other half of a doubleheader as a
    runner-up. What is being asserted here is much narrower — that a row is the
    same fixture as the winner, written a second time — so every one of these
    must hold:

    1. **The claim is id-anchored** (ruling 048 arm B). Only a provider that can
       dereference its own id against its own schedule gets to say two of our
       rows are its one fixture. Today that is ESPN alone.
    2. **The winner actually holds the claim's id.** If `_attach_claim` refused
       because the winner already carries a DIFFERENT id for this provider, then
       this fixture is not that row's game and the whole match is suspect. Assert
       nothing.
    3. **The candidate holds NO id for this provider.** A row that answers to a
       different fixture of the same provider is a different game and says so.
       This is the guard that a bound doubleheader partner trips.
    4. **The candidate is within `_SAME_FIXTURE_MAX_SEPARATION`** of the winner,
       and carries no substance of its own — no score, no probability. Together
       these describe #2263's twin exactly: a bare row a minute away. An unbound
       doubleheader partner that is hours away fails the first; one that has been
       priced fails the second.

    Under-tagging is the intended failure direction. A duplicate we miss stays
    visible and stays fixable; a distinct game we tag is a game the product
    stops showing.
    """
    if not claim.schedule_derived:
        return []
    if _claim_id_value(winner, claim.source) != claim.source_id:
        return []
    if winner.commence_time is None:
        return []

    proven = []
    for candidate in also_matched:
        if candidate.id == winner.id:
            continue
        if _claim_id_value(candidate, claim.source) is not None:
            continue
        if candidate.commence_time is None:
            continue
        separation = abs(candidate.commence_time - winner.commence_time)
        if separation > _SAME_FIXTURE_MAX_SEPARATION:
            continue
        if _has_substance(candidate):
            continue
        proven.append(candidate)
    return proven


async def _record_proven_duplicates(
    session: AsyncSession,
    winner: Event,
    also_matched: list[Event],
    identity: EventIdentity,
) -> None:
    """Tag every runner-up `_proven_duplicates` accepts.

    This is a LABEL and nothing else — the same one `_tag_duplicate_of` already
    writes for an anchor `COLLISION`, reached by the other road. Nothing is
    deleted, nothing is repointed, and both rows stay addressable, because
    applying a repair from a detection is how a wrong detection becomes data
    loss (gotcha #21). What consumes the label is the read side: a row proven to
    duplicate another stops being printed as a second card.
    """
    if not also_matched:
        return
    for duplicate in _proven_duplicates(winner, also_matched, identity.claim):
        await _tag_duplicate_of(session, duplicate.id, winner.id)


def _attach_claim(event: Event, claim: EventClaim, *, espn_id_is_held: bool) -> bool:
    """Attach a source's ID to an event. Idempotent — won't overwrite existing IDs.

    Returns True when this call ESTABLISHED a binding that did not exist before —
    i.e. it wrote an id into a previously-empty column. That return is what the
    anchor write path uses to tell a new correspondence from a repeat poll
    (#2213); every caller that ignores it behaves exactly as before.
    """
    if claim.source == "odds_api":
        if not event.external_id:
            event.external_id = claim.source_id
            return True
        if event.external_id != claim.source_id:
            logger.info(
                "Event %d already has external_id=%s, incoming=%s (same game, different API ID)",
                event.id, event.external_id, claim.source_id,
            )
    elif claim.source == "statpal":
        if not event.statpal_fixture_id:
            event.statpal_fixture_id = claim.source_id
            return True
    elif claim.source == "espn":
        # `not event.espn_id` asks whether THIS row has one. `espn_id_is_held`
        # is the other half — does another row already wear it — and #2017's
        # whole finding is that the first question alone lets a duplicate be
        # BORN carrying the collision, because the create path below reaches
        # this same arm. Required, not defaulted: a permissive default is a
        # guard the next caller can forget, and forgetting it re-opens #2693.
        if not event.espn_id and not espn_id_is_held:
            event.espn_id = claim.source_id
            return True
    return False


async def _espn_claim_id_is_held(session, claim: "EventClaim", event: Event | None) -> bool:
    """Is this ESPN claim's id already worn by some OTHER row? (#2017/#2693)

    ``False`` for every non-ESPN claim and for a claim with no id — there is
    nothing to contest. ``event`` is excluded from the search (and may be
    ``None`` on the create path, where no row exists yet to exclude).
    """
    if claim.source != "espn" or not claim.source_id:
        return False

    holder = await espn_id_holder(
        session, claim.source_id, exclude_event_id=getattr(event, "id", None)
    )
    if holder is not None:
        logger.warning(
            "registry: ESPN claim %s NOT stamped — event %s already holds it. "
            "The row keeps its NULL rather than a contradicted id (#2017/#2693).",
            claim.source_id, holder,
        )
    return holder is not None


#: Per-provider id column on ``events``, for the providers that have one. The
#: same three arms ``_attach_claim`` writes, read back so a caller can ask "is
#: this claim's id ALREADY the id on this row?" without duplicating the mapping.
_SOURCE_ID_COLUMN = {
    "odds_api": "external_id",
    "statpal": "statpal_fixture_id",
    "espn": "espn_id",
}


def claim_is_same_record(event: Event, claim: EventClaim) -> bool:
    """Is this claim the provider re-reading the row it already owns? (q066b)

    True only for an EXACT id identity: the provider has an id column on
    ``events`` and the value in it equals this claim's id. That is Step 1 —
    reached with no time window and no name match — so it carries no absorption
    risk of its own, and it is the one condition under which a second reading
    from the same source is a REVISION rather than a rival.

    False for the id-column-less providers (``kalshi``, ``polymarket``): they
    reach a row through the anchor channel, not through a column, so "the id on
    the row" is not a question this function can answer for them, and answering
    it optimistically would hand a revision right to the sources ranked 0.
    """
    column = _SOURCE_ID_COLUMN.get(claim.source)
    if column is None:
        return False
    existing = getattr(event, column, None)
    return bool(existing) and existing == claim.source_id


def _update_fields_by_priority(
    event: Event, identity: EventIdentity, *, same_record: bool = False,
) -> None:
    """Update event fields if the incoming source has higher priority.

    Source priority: ESPN > StatPal > Odds API > prediction markets.
    Higher-priority sources overwrite team names and commence_time.

    ``commence_time`` additionally accepts a same-record revision at parity —
    see ``commence_time_write_authorized``. Team names deliberately do NOT: the
    ship this rides is a wrong START TIME (q066b), and a name rewrite is a
    different blast radius that no evidence here asks for.

    ``same_record`` is a PARAMETER and not recomputed here, because the only
    honest moment to ask it is before ``_attach_claim`` runs (CERT-671
    follow-up). It **defaults to False** — fail closed. A caller that has not
    established the claim's provenance gets the pre-q066b behaviour, which is
    the conservative one; the alternative default, recomputing from the row,
    would hand revision authority to exactly the caller who forgot to think
    about it.
    """
    incoming_priority = _SOURCE_PRIORITY.get(identity.claim.source, 0)
    current_priority = _SOURCE_PRIORITY.get(event.commence_time_source or "", 0)

    swapped_placeholder = _match_one_sided_placeholder(
        event, identity.home_team_name, identity.away_team_name
    )
    if swapped_placeholder is True:
        aligned_home = identity.away_team_name
        aligned_away = identity.home_team_name
    else:
        aligned_home = identity.home_team_name
        aligned_away = identity.away_team_name

    if incoming_priority > current_priority:
        # Higher-priority source: update team names, but never replace a real
        # team name with a placeholder token such as "TBD".
        if aligned_home and (
            is_placeholder(event.home_team_name) or not is_placeholder(aligned_home)
        ):
            event.home_team_name = aligned_home
        if aligned_away and (
            is_placeholder(event.away_team_name) or not is_placeholder(aligned_away)
        ):
            event.away_team_name = aligned_away
    elif (
        swapped_placeholder is not None
        and (incoming_priority >= current_priority or same_record)
        and getattr(event, "status", None) not in ("completed", "closed")
    ):
        # #16899: Fill a one-sided placeholder (e.g. "TBD") with the aligned
        # real team name even at equal priority (or on a same-record update).
        if is_placeholder(event.home_team_name) and aligned_home:
            event.home_team_name = aligned_home
        if is_placeholder(event.away_team_name) and aligned_away:
            event.away_team_name = aligned_away

    # commence_time has its own authority question, because it accepts one thing
    # the team names do not: the owning provider revising its own record (q066b).
    outranks, _why = commence_time_write_authorized(
        event.commence_time_source,
        identity.claim.source,
        same_record_revision=same_record,
    )
    if identity.commence_time and outranks and not identity.commence_time_is_placeholder:
        apply_authorized_commence_time(
            event,
            identity.commence_time,
            identity.commence_time_source or identity.claim.source,
            attributed_to=identity.claim.source,
        )


def apply_authorized_commence_time(
    event: Event,
    new_commence: datetime,
    new_source: Optional[str],
    *,
    attributed_to: Optional[str] = None,
) -> str:
    """Apply :func:`authorized_commence_time_write`'s decision to ``event``.

    The ORM-mutating form, and the one the registry has always used: it decides
    and writes in one breath, which is correct for ``_update_fields_by_priority``
    because that caller is already holding the row it is building.

    A caller that must write ATOMICALLY — Phase 1.5, which decided minutes before
    it writes and cannot let a score landing in between be overwritten — asks
    :func:`authorized_commence_time_write` for the same decision as a dict of
    column writes and issues its own conditional UPDATE. Both go through the one
    decision function, so the #46 guard still exists exactly once.

    Returns what happened, for the caller's counters: ``"refused_inversion"``,
    ``"corrected_and_voided"``, or ``"corrected"``. Never
    ``"corrected_and_unstarted"`` — this form does not forward
    ``unstart_when_future``, deliberately, so the registry's own mint/link path
    keeps exactly the behaviour it had before #6073 rung 2 armed that flag for
    Phase 1.5 alone. A future caller that wants it asks the decision function.
    """
    outcome, writes = authorized_commence_time_write(
        event, new_commence, new_source, attributed_to=attributed_to,
    )
    for column, value in writes.items():
        setattr(event, column, value)
    return outcome


def authorized_commence_time_write(
    event: Event,
    new_commence: datetime,
    new_source: Optional[str],
    *,
    attributed_to: Optional[str] = None,
    unstart_when_future: bool = False,
    now: Optional[datetime] = None,
) -> tuple[str, dict]:
    """Decide an ALREADY-AUTHORIZED ``commence_time`` write, WITHOUT applying it.

    Extracted from ``_update_fields_by_priority`` for #6073 rung 2, for the same
    reason ``commence_time_write_authorized`` was extracted for #2018: the
    authority question now has a second caller (Phase 1.5's Polymarket venue
    redate, which reaches an ALREADY-LINKED row the registry never re-sees
    because every mint/link phase selects ``event_id IS NULL``), and the #46
    inversion guard must not be restated at the new call site. A guard that
    exists twice is a guard that will disagree with itself.

    **Authorization is the CALLER's job and is not re-asked here** — the name
    says so. Every caller asks ``commence_time_write_authorized`` first; this
    function is only the decision and the invariant that constrains it.

    SEPARATED FROM THE WRITE FOR CERT-2836. The #46 guard reads four volatile
    columns off ``event``, and a caller that decided minutes ago must be able to
    put those same four in the WHERE clause of an atomic UPDATE rather than
    trusting them. Returning the writes instead of performing them is what lets
    Phase 1.5 do that without a second copy of the invariant — a guard that
    exists twice is a guard that will disagree with itself, which is the whole
    reason this was extracted from ``_update_fields_by_priority`` for #6073.

    ``unstart_when_future`` — OFF BY DEFAULT, AND THAT DEFAULT IS THE WHOLE POINT.
    A correction that moves a `live`/`suspended` row's start into the FUTURE has
    said, in the same breath, that the match has not been played; leaving the
    badge behind writes an honest date under a wrong state. lane1b measured the
    cost of the date-only write on this exact population: `suspended` renders as
    "No result reported", `transition_event_statuses` has no `suspended ->
    scheduled` edge (its four are `scheduled->live`, `live->suspended`,
    `suspended->live`, `suspended->retired`), so nothing in the state machine ever
    drains the row — it keeps a "no result" badge over a kickoff days away,
    forever.

    It is a FLAG rather than the new behaviour because the population it is right
    for is not the population this function serves. ``_update_fields_by_priority``
    — every mint and link in the registry — would newly un-start any live row that
    a schedule source moves forward, which is a widening across every provider
    that nobody has measured and that #6073 never asked for. The flag keeps that
    caller byte-identical and arms only the rail whose band was measured.

    The four refusals mirror :func:`app.tasks.polymarket.redate_target`'s
    deliberately, because the two writers must AGREE on the rows both can reach:
    a score (even ``0``), a period, a running clock or any ``completed_at`` all
    mean something reported on this game, and a row something reported on is not
    one we may silently un-start. Measured 0 of 566 across the production band, so
    they refuse nothing today and are the guard that holds the day one appears.
    The status band is the other half of that agreement: only `live` and
    `suspended` are states a future kickoff contradicts.

    ``now`` is injected, never read from the wall clock here, so a test pins the
    future/past branch by passing an instant rather than by offsetting against a
    clock it also has to reason about (gotcha #44).

    Returns ``(outcome, writes)``: the outcome for the caller's counters
    (``"refused_inversion"``, ``"corrected_and_voided"``,
    ``"corrected_and_unstarted"``, ``"corrected"``) and the exact
    ``{column: value}`` map to apply. A refusal returns an EMPTY map, so
    "apply the writes" is always the right thing for a caller to do with it.
    """
    # Guard (#46 invariant; gotcha #32 family): refuse to move
    # commence_time to a value AFTER an already-completed event's
    # completed_at. That inversion (completed_at < commence_time) means we
    # folded a higher-priority source's forward commence_time onto the
    # WRONG sibling (series row-reuse / doubleheader). The ESPN write path
    # already guards this; the registry did not. Only the commence_time
    # move is refused — team-name updates at the caller still apply.
    #
    # UNLESS the settlement it would invert is itself a staleness artifact —
    # an unscored row a wall-clock net closed for a game that had not been
    # played. Then the inversion is evidence ABOUT THE COMPLETION, not about
    # the start, and refusing the correction is what keeps an unplayed match
    # wearing a FINAL badge. The scored case is untouched, so a real result
    # still wins every argument (gotcha #21).
    #
    # Asked only of a row that HAS a completion. An unsettled row cannot
    # carry an artifact settlement, so the score columns are never read on
    # the overwhelmingly common path.
    label = attributed_to or new_source
    inverts = event.completed_at is not None and commence_correction_inverts_completion(
        new_commence, event.completed_at
    )
    artifact = inverts and settlement_is_a_staleness_artifact(
        event.status, event.home_score, event.away_score,
        new_commence, event.completed_at,
    )
    if inverts and not artifact:
        logger.warning(
            "Refusing commence_time move on completed event %s: incoming "
            "commence=%s is AFTER completed_at=%s (would invert #46 "
            "invariant — likely wrong-sibling match from source %s)",
            event.id, new_commence, event.completed_at, label,
        )
        return "refused_inversion", {}

    writes = {
        "commence_time": new_commence,
        "commence_time_source": new_source,
    }
    if artifact:
        # Void the artifact, exactly as `repair_inverted_mlb_events`
        # voids its own: back to `scheduled` with no completion. The
        # 60-second `transition_event_statuses` re-promotes it to `live`
        # off the CORRECTED start, so this un-settles without asserting
        # anything about when the match will actually be played.
        logger.info(
            "Voiding staleness-artifact settlement on event %s: %s->scheduled, "
            "completed_at %s cleared (unscored, and %s moved the start to %s)",
            event.id, event.status, event.completed_at, label, new_commence,
        )
        writes["status"] = "scheduled"
        writes["completed_at"] = None
        return "corrected_and_voided", writes
    if unstart_when_future and _correction_unstarts_the_row(event, new_commence, now):
        # The date said it: a match whose kickoff is still ahead has not gone
        # stale, so `suspended` (which the event page renders as "No result
        # reported") and `live` are both positively wrong. `scheduled` is the
        # honest state, and the 60-second promotion gate takes the row live at
        # the real hour off the corrected start.
        logger.info(
            "Un-starting event %s: %s->scheduled, %s moved the start to %s, "
            "which is still in the future and nothing has reported on the game",
            event.id, event.status, label, new_commence,
        )
        writes["status"] = "scheduled"
        return "corrected_and_unstarted", writes
    return "corrected", writes


def _correction_unstarts_the_row(
    event: Event, new_commence: datetime, now: Optional[datetime],
) -> bool:
    """Does moving this row's start to ``new_commence`` prove it has not begun?

    Pure and separate so every refusal is provable without building a write map,
    and so the predicate can be read as one sentence rather than as a condition
    stitched across a branch. See :func:`authorized_commence_time_write` for why
    each clause is here and why it mirrors
    :func:`app.tasks.polymarket.redate_target`.
    """
    if event.status not in ("live", "suspended"):
        return False
    if (
        event.home_score is not None
        or event.away_score is not None
        or event.period is not None
        or event.game_clock is not None
        or event.completed_at is not None
    ):
        return False
    reference = now or datetime.now(timezone.utc)
    reference = reference if reference.tzinfo else reference.replace(tzinfo=timezone.utc)
    target = (
        new_commence
        if new_commence.tzinfo
        else new_commence.replace(tzinfo=timezone.utc)
    )
    return target > reference


# ── Sport resolution cache ──────────────────────────────────────────

_sport_id_cache: dict[str, int] = {}


async def _resolve_sport_id(session: AsyncSession, sport_key: str) -> Optional[int]:
    """Resolve sport key string to sport_id integer. Cached."""
    if sport_key in _sport_id_cache:
        return _sport_id_cache[sport_key]

    result = await session.execute(
        select(Sport.id).where(Sport.key == sport_key)
    )
    row = result.first()
    if row:
        _sport_id_cache[sport_key] = row.id
        return row.id
    return None


# ── Post-creation audit ─────────────────────────────────────────────

async def audit_event_counts(
    session: AsyncSession,
    sport_key: str,
    espn_events_by_date: dict[str, list],
) -> list[dict]:
    """Compare our event count per date against ESPN's schedule count.

    Returns a list of date/sport pairs where we have MORE events than
    ESPN, indicating possible duplicates.
    """
    from sqlalchemy import func

    sport_id = await _resolve_sport_id(session, sport_key)
    if not sport_id:
        return []

    alerts = []
    for date_str, espn_events in espn_events_by_date.items():
        espn_count = len(espn_events)
        if espn_count == 0:
            continue

        # Count our scheduled/live events for this sport on this date
        # Use a 36-hour window to catch UTC boundary crossings
        from datetime import datetime as _dt
        try:
            date_noon = _dt.strptime(date_str, "%Y%m%d").replace(
                hour=12, tzinfo=timezone.utc
            )
        except ValueError:
            continue

        our_count_result = await session.execute(
            select(func.count(Event.id)).where(
                Event.sport_id == sport_id,
                Event.commence_time.between(
                    date_noon - timedelta(hours=18),
                    date_noon + timedelta(hours=18),
                ),
                Event.status.in_(["scheduled", "live"]),
            )
        )
        our_count = our_count_result.scalar() or 0

        if our_count > espn_count:
            alerts.append({
                "sport_key": sport_key,
                "date": date_str,
                "our_count": our_count,
                "espn_count": espn_count,
                "excess": our_count - espn_count,
            })
            logger.warning(
                "DUPLICATE ALERT: %s on %s — we have %d events, ESPN has %d (excess: %d)",
                sport_key, date_str, our_count, espn_count, our_count - espn_count,
            )

    return alerts

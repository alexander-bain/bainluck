"""Which ESPN competition IS this tennis event? — the anchor, and its receipt.

═══ WHY THIS EXISTS: 30,199 TENNIS ROWS, ZERO ANCHORS (lane1/057 STEP 0) ═══

Measured 2026-09-02 across production::

    tennis_atp          13,876 rows   with espn_id: 0
    tennis_other         8,003                      0
    tennis_wta           4,792                      0
    tennis_atp_us_open      95                      0
    tennis_wta_us_open      98                      0
    ... every tournament bucket below them
                        ──────                     ──
                        30,199                      0

``espn_sync`` — the task that corrects ``status``, ``commence_time`` and
``completed_at`` from the authority — contains the string "tennis" zero times
in 1,739 lines.  It has never run for a tennis row, and it could not: it writes
through ``espn_id``, and no tennis row has one.  ``tournament_slate`` reads the
same ESPN tennis scoreboard already, but only to RENDER a hub card; it writes
nothing back to ``events``.

So a tennis ``events`` row is whatever ``odds_api`` last said plus whatever the
wall-clock staleness nets did to it, and **the authority has no channel to
correct it**.  What that cost, on the live US Open board at 2026-09-02T18:50Z:
Linette v Jones served as ``closed 0-1`` while ESPN scored her second set, and
three rows held ``status='live'`` and a ``completed_at`` at the same time —
which the serve layer resolves as *completed*, so ``/api/events/15293808`` said
"Final, Bonzi 3-1" while Bonzi was playing the fourth set.

Ruling D27 says event-graph correctness outranks card freshness.  For tennis the
graph had no authority wired into it at all.  This module is the join that lets
one be.

═══ THE JOIN, AND WHY IT IS THREE PASSES ═══

The key is the **unordered pair of player names**, which ``espn_tennis`` already
establishes as the only sound tennis join: two players meet at most once in a
knockout draw, so the pair is a key and a single name is not.

Three passes, strictest first, each requiring **exactly one** candidate in the
whole draw.  Measured over all 194 US Open ``events`` rows against the 478
singles competitions on the live board, 2026-09-02T21:0xZ::

    pass 1  exact pair_key                     174     89.7%
    pass 2  both names agree (token sets)       13     ->  96.4%
    pass 3  one name agrees + shared surname     3     ->  97.9%
    refused no candidate                         4

Pass 2 exists because ESPN and Odds API disagree on word order and on how much
of a name to print: ``Wang Xiyu``/``Xiyu Wang``, ``Camila Osorio``/``Maria
Camila Osorio Serrano``, ``Martin Damm``/``Martin Damm Jr.``.  All 13 are one
person under ``player_names.names_agree``, which is the comparator the slate
has used for this since CERT-548.

Pass 3 exists because ``names_agree`` is a person-level test and two real
classes defeat it: a transliteration (``Aleksandr``/``Alexander`` Shevchenko)
and a diminutive (``Caty``/``Catherine`` McNally) — neither is a prefix of the
other, so no token rule short of a nickname table will join them.  The PAIRING
is what rescues them: the opponent agrees outright, the surname is shared whole,
and exactly one competition in a 478-row draw satisfies both.  It is the pair
doing the work, which is the same principle as pass 1.

═══ AND WHAT IT REFUSES, WHICH IS THE POINT ═══

The 4 refusals are not near-misses to be tuned away.  In every one, a player we
name **is not in the ESPN draw at all**, and the opponent played someone else::

    15293812  Marin Cilic v Andrey Rublev      Cilic absent; Rublev bt Virtanen
    15293823  Juan M Cerundolo v Casper Ruud   Ruud absent; Cerundolo bt Gea
    15293674  Potapova v Tereza Valentova      Valentova absent; Potapova bt Semenistaja
    15293847  Rafael Jodar v Kokkinakis        Kokkinakis absent; Jodar bt Bu Yunchaokete

These are fabricated pairings — the class ruling D26a names, and the Jodar row
is the one ``tournament_slate`` already documents as ``espn:182703``.  A looser
matcher would anchor each of them to *the opponent's real match* and then let
the authority write that match's score onto our wrong fixture, which is worse
than the blank we have now.  **The refusal is a finding**, and
:func:`anchor_receipt` is how it gets said out loud rather than counted as a
miss: it names the player the draw does not contain.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Optional

from app.services.espn_tennis import DOUBLES_SLUGS, is_placeholder_pairing, pair_key
from app.utils.authority_tennis_names import is_doubles_name
from app.utils.espn_helpers import (
    clear_authority_not_started,
    play_evidence,
    stamp_authority_not_started,
)
from app.utils.player_names import name_tokens, names_agree, shares_substantial_token
from app.utils.proven_duplicates import read_orientation_agrees
from app.utils.start_time_authority import provider_may_set_start

#: The pass that produced a link, in the order they are tried. Carried on the
#: receipt so a widening can be measured against the population it widened —
#: "pass 3 went from 3 to 60" is a review trigger, and a bare match count
#: cannot say it.
MATCH_EXACT_PAIR = "exact-pair-key"
MATCH_NAMES_AGREE = "names-agree"
MATCH_PAIRING_ANCHORED = "pairing-anchored"

#: Why no link was written. Every one is a sentence a person can act on.
REJECT_NO_CANDIDATE = "no-candidate"
REJECT_AMBIGUOUS = "ambiguous"
REJECT_UNNAMED_EVENT = "event-names-no-pair"
REJECT_EMPTY_BOARD = "authority-dark"
REJECT_OFF_BOARD = "off-board"

#: How far our ``commence_time`` may sit from ESPN's competition date and still
#: be the same match.
#:
#: ═══ THE PAIR IS A KEY WITHIN A DRAW, NOT ACROSS TOURNAMENTS ═══
#:
#: ``espn_tennis``' own docstring says the join is the unordered pair "within a
#: draw", and the first version of this module dropped those three words.  What
#: that cost, measured over all 1,000 in-window tennis rows on 2026-09-02:
#: **58 ESPN competitions were claimed by more than one of our events**, and
#: competition 182710 was claimed by four — a ``tennis_atp_cincinnati_open``
#: row, a ``tennis_other`` row, a bare ``tennis_atp`` row and the
#: ``tennis_atp_us_open`` row that actually is it.  Cerundolo and Gea met in
#: Cincinnati AND at Flushing Meadows, so the pair keys are identical and the
#: matcher had nothing to tell them apart.  Anchoring the Cincinnati row would
#: then let the US Open's state be written onto it — the authority write turning
#: into a corruption channel.
#:
#: Three days, and the margin is measured rather than picked.  Every one of the
#: 190 US Open anchors sits within **1.47 days** of ESPN's clock (138 within
#: half a day; the tail is the TBD placeholder at midnight ET on rows whose real
#: session is the next afternoon).  Cincinnati is a fortnight away.  Nothing in
#: between.
#:
#: This is NOT the date-matching ``espn_tennis`` refuses.  That warning is about
#: picking WHICH competition inside a draw — where a rain delay moves a fixture
#: and the pair already answers it uniquely.  Here the date is doing one job the
#: pair provably cannot: saying which TOURNAMENT, at a granularity no rain delay
#: comes near.
SAME_TOURNAMENT_DAYS = 3.0


def within_tournament_window(
    our_commence_time: Any,
    competition: dict[str, Any],
    *,
    max_days: float = SAME_TOURNAMENT_DAYS,
) -> bool:
    """Could this competition and this event be the same tournament's match?

    An unreadable date on EITHER side returns ``True`` — a missing clock is a
    fact about the read, and letting it refuse would silently narrow the pool to
    nothing.  The pair still has to match; this only ever removes candidates the
    pair would otherwise tie.
    """
    espn_start = parse_espn_moment(competition.get("date"))
    if espn_start is None or our_commence_time is None:
        return True
    try:
        apart = abs((espn_start - our_commence_time).total_seconds())
    except TypeError:
        # A naive `commence_time` cannot be compared with an aware one. Refusing
        # to guess a timezone is this codebase's posture everywhere else.
        return True
    return apart <= max_days * 86400.0


def anchorable_competitions(
    competitions: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """The competitions an event may be anchored to: two real, named players.

    A half-read pairing and a draw placeholder are both removed here rather than
    inside the passes, so every pass below can assume two names and none of them
    has to re-derive what "a real fixture" means.
    """
    return [
        competition
        for competition in competitions
        if len(competition.get("players") or []) == 2
        and all(competition.get("players") or [])
        and not is_placeholder_pairing(competition["players"])
    ]


def same_kind_competitions(
    ours: list[str], competitions: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The draws a row can belong to. Pure. #12450.

    A row whose two names are both teams ("Baker/Dunn") reads only the doubles
    draws, and every other row reads only the singles draws. ``Alan Baker / Carl
    Dunn`` holds every word of ``Alan Baker``, so without this a doubles row
    could take the singles match its first two players are also in.
    """
    doubles_row = len(ours) == 2 and all(is_doubles_name(name) for name in ours)
    return [c for c in competitions if (c.get("draw") in DOUBLES_SLUGS) == doubles_row]


def side_agrees(ours: str, theirs: str) -> bool:
    """Is one side of a pairing the same player, or the same doubles team? (#12450)

    A team is read player by player and each player is used once, in either
    order, so ``Baker/Dunn`` is ``Alan Baker / Carl Dunn``. Read as one bag of
    words, ``Martin/Thomas`` would agree with ``Thomas Martin / Andre Green``.
    A team never agrees with one player, and a team with an unreadable half
    agrees with nobody.
    """
    if not (is_doubles_name(ours) or is_doubles_name(theirs)):
        return names_agree(ours, theirs)
    team, other = str(ours).split("/"), str(theirs).split("/")
    if len(team) != 2 or len(other) != 2 or not all(map(name_tokens, team + other)):
        return False
    return (names_agree(team[0], other[0]) and names_agree(team[1], other[1])) or (
        names_agree(team[0], other[1]) and names_agree(team[1], other[0])
    )


def pairing_matches(ours: list[str], theirs: list[str]) -> bool:
    """Do these two pairings name the same two people? (pass 2)

    Both orderings tried, because ESPN's competitor order is ingest order and
    ours is home/away from a different source entirely.

    Unlike ``player_names.pairing_agrees`` — which answers "does the authority
    CONTRADICT this fixture" and therefore treats silence as agreement — this
    demands two real names on both sides.  A matcher that inherited the
    permissive reading would anchor an event to the first competition with a
    missing name.
    """
    if len(ours) != 2 or len(theirs) != 2:
        return False
    if not all(ours) or not all(theirs):
        return False
    straight = side_agrees(ours[0], theirs[0]) and side_agrees(ours[1], theirs[1])
    crossed = side_agrees(ours[0], theirs[1]) and side_agrees(ours[1], theirs[0])
    return straight or crossed


def pairing_anchors(ours: list[str], theirs: list[str]) -> bool:
    """One side agrees outright, the other shares a whole surname. (pass 3)

    The weaker half is deliberately EXACT token equality
    (:func:`player_names.shares_substantial_token`), not the prefix rule: the
    prefix tolerance is safe when both names must agree and becomes a wildcard
    when only one does.  ``Caty``/``Catherine`` share ``mcnally``; ``Cilic`` and
    ``Rublev`` share nothing, which is what keeps the four fabricated pairings
    refused.

    The strong side must ALSO share a substantial token, so a fully-agreeing
    pair of one-letter tokens cannot stand in for the anchor.

    ALL FOUR ASSIGNMENTS ARE TRIED, and that is not the same as the two
    orderings :func:`pairing_matches` needs.  There, both names must agree, so
    "straight or crossed" exhausts it.  Here the two sides play DIFFERENT roles
    — one agrees, the other only shares a surname — so each ordering has to be
    tried with each side as the strong one.  The first version looped over
    ``((0, 0), (0, 1))`` and therefore only ever asked whether OUR FIRST name
    was the agreeing one; it linked ``[Koevermans, Caty McNally]`` against
    ``[Catherine McNally, Koevermans]`` (strong name at index 0) and silently
    refused the same fixture written the other way round.

    NEVER FOR DOUBLES (#12450).  A team is two surnames, so two teams that share
    one are a team and another team with one of its players, which is a different
    match.  Both teams have to agree outright, in :func:`pairing_matches`.
    """
    if len(ours) != 2 or len(theirs) != 2:
        return False
    if not all(ours) or not all(theirs):
        return False
    if any(is_doubles_name(name) for name in (*ours, *theirs)):
        return False
    for strong_ours, strong_theirs in ((0, 0), (0, 1), (1, 0), (1, 1)):
        weak_ours, weak_theirs = 1 - strong_ours, 1 - strong_theirs
        if (
            names_agree(ours[strong_ours], theirs[strong_theirs])
            and shares_substantial_token(ours[strong_ours], theirs[strong_theirs])
            and shares_substantial_token(ours[weak_ours], theirs[weak_theirs])
        ):
            return True
    return False


def _absent_players(ours: list[str], competitions: list[dict[str, Any]]) -> list[str]:
    """Which of our two names does the draw not contain, under any pairing?

    THE RECEIPT THAT MAKES A REFUSAL ACTIONABLE.  "no candidate" is a fact about
    our search; "Casper Ruud is not in this draw" is a fact about the fixture,
    and it is the one that says the row is fabricated rather than that the
    matcher is weak.
    """
    absent = []
    for name in ours:
        if not name:
            continue
        present = any(
            any(side_agrees(name, theirs) for theirs in competition["players"])
            for competition in competitions
        )
        if not present:
            absent.append(name)
    return absent


def anchor_receipt(
    ours: list[str],
    competitions: Iterable[dict[str, Any]],
    *,
    our_commence_time: Any = None,
    max_days: float = SAME_TOURNAMENT_DAYS,
) -> dict[str, Any]:
    """Anchor one event's pairing, and say why — link or refusal, always both.

    Returns ``{espn_competition_id, method, reason, candidates, absent_players}``
    where ``espn_competition_id`` is ``None`` unless exactly one competition
    matched.  ``candidates`` lists the competition ids a pass found, so an
    ``ambiguous`` refusal can be read without re-running the match.

    ``our_commence_time`` narrows the pool to competitions within
    :data:`SAME_TOURNAMENT_DAYS` — the tournament discriminator the pair cannot
    provide.  Passing ``None`` disables it, which is only right for a caller
    that has already scoped the board to one tournament.

    ═══ FOUR REFUSALS, AND THEY MEAN FOUR DIFFERENT THINGS ═══

    Collapsing them into "no match" is what would make this an audit instead of
    a receipt, because only two of the four are about the fixture at all:

    ``authority-dark``   the board itself is empty — we know nothing, and that
                         is a fact about the read (gotcha #53).
    ``off-board``        neither of our players is on this board within the
                         window.  A Cincinnati fixture read against the US Open
                         scoreboard, and the ordinary case at any scope wider
                         than one tournament.  **Not a defect.**
    ``no-candidate``     with ``absent_players`` naming exactly the player the
                         draw does not contain while the OPPONENT is right
                         there.  This is the fabricated-pairing shape, and it is
                         the one that says the row is wrong rather than that the
                         matcher is weak.
    ``ambiguous``        two competitions fit; refusing beats guessing.

    Nothing here touches the database, so the acceptance number can be
    re-derived from a saved payload by anybody.
    """
    board = anchorable_competitions(competitions)

    if not board:
        # AN EMPTY BOARD IS A FACT ABOUT THE READ (gotcha #53). A scoreboard we
        # failed to fetch and a tournament with no matches produce the same
        # empty list, and neither is evidence that this event is wrong.
        return {
            "espn_competition_id": None,
            "method": None,
            "reason": REJECT_EMPTY_BOARD,
            "candidates": [],
            "absent_players": [],
        }

    if len(ours) != 2 or not all(ours):
        return {
            "espn_competition_id": None,
            "method": None,
            "reason": REJECT_UNNAMED_EVENT,
            "candidates": [],
            "absent_players": [],
        }

    pool = [
        c for c in board
        if within_tournament_window(our_commence_time, c, max_days=max_days)
    ]

    if not pool:
        # The board is real and none of it is near this event's date — a
        # different tournament's fixture, not a broken one.
        return {
            "espn_competition_id": None,
            "method": None,
            "reason": REJECT_OFF_BOARD,
            "candidates": [],
            "absent_players": [],
        }

    passes = (
        (MATCH_EXACT_PAIR, lambda c: c.get("pair_key") == pair_key(ours)),
        (MATCH_NAMES_AGREE, lambda c: pairing_matches(ours, c["players"])),
        (MATCH_PAIRING_ANCHORED, lambda c: pairing_anchors(ours, c["players"])),
    )

    for method, test in passes:
        hits = [c for c in pool if test(c)]
        if len(hits) == 1:
            return {
                "espn_competition_id": hits[0]["espn_competition_id"],
                "method": method,
                "reason": None,
                "candidates": [hits[0]["espn_competition_id"]],
                "absent_players": [],
            }
        if len(hits) > 1:
            # AMBIGUITY STOPS THE SEARCH — it does not fall through to a looser
            # pass. A later pass is strictly more permissive, so it can only
            # find MORE of the same collision; falling through would turn "two
            # candidates" into "several" and then into a coin flip.
            return {
                "espn_competition_id": None,
                "method": method,
                "reason": REJECT_AMBIGUOUS,
                "candidates": [c["espn_competition_id"] for c in hits],
                "absent_players": [],
            }

    absent = _absent_players(ours, pool)
    if len(absent) == 2:
        # NEITHER player is here. This event belongs to some other tournament,
        # which is the ordinary reading and never a claim about the fixture.
        return {
            "espn_competition_id": None,
            "method": None,
            "reason": REJECT_OFF_BOARD,
            "candidates": [],
            "absent_players": absent,
        }

    return {
        "espn_competition_id": None,
        "method": None,
        "reason": REJECT_NO_CANDIDATE,
        "candidates": [],
        "absent_players": absent,
    }


#: The statuses a replaced-player hold takes a row out of (#8288). A settled row
#: is never touched: it already stopped claiming the match is to come or under
#: way, and un-settling it is the authority's job, not a refusal's.
REPLACED_PLAYER_HOLD_FROM = frozenset({"live", "scheduled"})


def replaced_player(
    *,
    our_status: Any,
    our_espn_id: Any,
    ours: list[str],
    receipt: dict[str, Any],
    competition: Optional[dict[str, Any]],
) -> Optional[str]:
    """The player ESPN took out of THIS row's own competition, or ``None``. (#8288)

    ═══ A WITHDRAWAL UNDER THE SAME COMPETITION ID ═══

    When a player withdraws before play, ESPN fills the slot with a lucky loser
    and keeps the competition id. Measured 2026-09-30: ``15320690`` Marcinko v
    Frech held ``espn_id 184289`` and read LIVE from 02:00Z with no score, while
    ``184289`` had become Frech v Jacquemot and Kalshi had halted both legs. The
    anchor pass refuses the row, correctly, as ``no-candidate`` (writing
    Jacquemot's result onto it would invent one), and until now it stopped
    there. Nothing else says the match will not be played, so the row sat LIVE
    until the wall-clock net retired it hours later.

    Every clause has to hold, and each one fails closed:

    * the row is still ``live`` or ``scheduled``;
    * the row holds an ESPN id and ``competition`` is THAT id, read on this
      pass. The id was stamped when both our players were in it, so it is the
      row's own record of the fixture, not a lookalike found by searching;
    * the receipt refused as ``no-candidate`` with exactly ONE absent player,
      so that player is missing from the whole tournament window, not just
      from this competition;
    * the competition still has two real, named players (no placeholder, no
      half-read pairing); and
    * our other player is in it and the absent one is not.

    A spelling drift cannot pass: it would have to break ``names_agree`` for
    one name only, on a pairing that name already matched when it was stamped.
    """
    if our_status not in REPLACED_PLAYER_HOLD_FROM:
        return None
    return _replaced_in_own_competition(
        our_espn_id=our_espn_id, ours=ours, receipt=receipt,
        competition=competition,
    )


#: The tag a withdrawn row carries once it gives its ESPN id back (#9797). The
#: suffix is the id it held, so the release is readable off the row and a
#: restore needs nothing but the row itself.
ESPN_ID_RELEASED_TAG_PREFIX = "provenance:espn-id-released:"


def released_espn_id(
    *,
    our_status: Any,
    our_espn_id: Any,
    ours: list[str],
    receipt: dict[str, Any],
    competition: Optional[dict[str, Any]],
) -> Optional[str]:
    """The ESPN id a withdrawn row must give back, or ``None``. (#9797)

    ═══ THE HOLD STOPPED THE ROW; THE ID STILL BLOCKED THE MATCH ═══

    :func:`replaced_player` takes a withdrawn match off the schedule and, on
    purpose, leaves its ``espn_id`` alone. But ESPN keeps the competition id for
    the lucky loser, so that id now names a DIFFERENT match, one we also hold.
    ``stamp_espn_id_if_unheld`` refuses that match every pass while the
    withdrawn row keeps the id, so the authority never reaches the row that is
    actually going to be played. Measured 2026-09-30 10:4xZ: all four rows the
    #8288 hold had suspended still held their competition's id. ``15320486``
    Musetti v Fery held ``183485``, which ESPN lists as Fery v Faria at
    ``02:00Z``, and our Fery v Faria row (``15322144``) printed a start twelve
    hours late with no anchor to correct it.

    The evidence is exactly the hold's, minus the status clause, so it can never
    release an id the hold would not have acted on. Status matters only one
    way: a SETTLED row keeps its id. Its result was written through that id, and
    un-anchoring a finished match is a question about the result, not about a
    draw change. ``suspended`` is released, because that is where the hold
    leaves the row, and a pass that runs after the hold must still be able to
    release it.
    """
    if our_status in SETTLED_STATUSES:
        return None
    if _replaced_in_own_competition(
        our_espn_id=our_espn_id, ours=ours, receipt=receipt,
        competition=competition,
    ) is None:
        return None
    return str(our_espn_id)


def _replaced_in_own_competition(
    *,
    our_espn_id: Any,
    ours: list[str],
    receipt: dict[str, Any],
    competition: Optional[dict[str, Any]],
) -> Optional[str]:
    """The evidence :func:`replaced_player` and :func:`released_espn_id` share.

    Every clause but the status one, which is where the two rules differ.
    """
    if not our_espn_id or competition is None:
        return None
    if str(competition.get("espn_competition_id")) != str(our_espn_id):
        return None
    if receipt.get("reason") != REJECT_NO_CANDIDATE:
        return None
    absent_players = receipt.get("absent_players") or []
    if len(absent_players) != 1 or len(ours) != 2 or not all(ours):
        return None
    if not anchorable_competitions([competition]):
        return None
    absent = absent_players[0]
    if absent not in ours:
        return None
    present = ours[1] if ours[0] == absent else ours[0]
    theirs = competition["players"]
    if any(names_agree(absent, name) for name in theirs):
        return None
    if sum(1 for name in theirs if names_agree(present, name)) != 1:
        return None
    return absent


#: ESPN slate state -> the ``events.status`` it authorises. ``in_progress``
#: already has lane1/054's ``play_refutes_upcoming`` folded into it upstream in
#: ``scoreboard_competitions``, so a match ESPN calls ``pre`` while scoring its
#: fourth set arrives here as ``in_progress``.
STATUS_BY_SLATE_STATE: dict[str, str] = {
    "upcoming": "scheduled",
    "in_progress": "live",
    "decided": "completed",
}

#: The statuses that mean "this event is over" in our own vocabulary. ``closed``
#: and ``completed`` are both settled; the authority write must not churn one
#: into the other, so a ``decided`` competition leaves an already-settled row's
#: status alone and only fills what is missing.
SETTLED_STATUSES = frozenset({"completed", "closed"})


def state_contradiction(
    our_status: Optional[str],
    our_completed_at: Any,
    espn_state: Optional[str],
    *,
    competition: Optional[dict[str, Any]] = None,
    now: Any = None,
) -> Optional[str]:
    """Does our row contradict the authority? — the needle, as one function.

    Returns a short reason, or ``None`` when the row and the board agree.  Three
    contradictions, and the first is visible without ESPN at all:

    * ``live-and-completed`` — ``status='live'`` with a ``completed_at`` set.
      A row cannot be both.  Three US Open rows held this at 2026-09-02T21:00Z
      (de Jong, Bergs, Jović): the staleness net closed them overnight off an
      ``odds_api`` ``commence_time`` stamped for the wrong day, then later
      writes flipped ``status`` back to ``live`` without revoking the close.
      The serve layer resolves the pair as *completed*, which is how a card
      printed "Final" over a match in its fourth set.
    * ``settled-but-in-play`` — we call it over, the authority is scoring it.
      **The revoking direction, and the clause that did not exist anywhere.**
      ``completed_at`` is only ever written, never cleared; nothing in the
      codebase said *the authority reports this match in progress, so the close
      was wrong.*
    * ``in-play-but-decided`` — we call it live, the authority finished it.
      A stale live card, the everyday shape of a match that ended while nothing
      was watching.
    * ``in-play-but-not-started`` — we call it live and ESPN's own clock puts
      the start in the future. Needs ``competition`` and ``now``; without them
      it is not reported, because the class cannot be judged without a clock.

    An ``espn_state`` of ``None`` yields ``None`` for the last two: a state we
    have no word for is not evidence about the event (gotcha #53).  The
    self-contradiction is still reported, because it needs no authority.
    """
    if our_status == "live" and our_completed_at is not None:
        return "live-and-completed"
    if espn_state is None:
        return None
    if espn_state == "in_progress" and our_status in SETTLED_STATUSES:
        return "settled-but-in-play"
    if espn_state == "decided" and our_status == "live":
        return "in-play-but-decided"
    if (
        espn_state == "upcoming"
        and our_status == "live"
        and competition is not None
        and espn_clock_says_not_started(competition, now)
    ):
        # WE SAY LIVE, ESPN SAYS IT STARTS LATER — a real start or a TBD day
        # still ahead (#9756). An `upcoming` whose clock has passed is a
        # scoreboard that has not caught up, and calling that a contradiction
        # would make the needle cry wolf every session.
        return "in-play-but-not-started"
    return None


#: A ``commence_time`` correction smaller than this is ESPN and Odds API
#: rounding the same start differently, not a fixture that moved. Writing on it
#: would churn every anchored row on every cycle for no reader-visible gain.
COMMENCE_DRIFT_TOLERANCE_SECONDS = 300

#: The ``events.commence_time_source`` values this function reads and writes.
#: Spelled as constants because they are not labels — they are the keys
#: ``event_registry._SOURCE_PRIORITY`` ranks, and a typo here does not fail, it
#: silently scores 0 and hands the column back to whoever polls next (#5971).
COMMENCE_SOURCE_ESPN = "espn"


def parse_espn_moment(value: Any) -> Optional[Any]:
    """ESPN's ``2026-09-02T15:05Z`` -> an aware datetime, or ``None``.

    Naive input is REFUSED rather than assumed UTC — the same posture
    ``tournament_slate._parse_moment`` takes, and for the same reason: stamping
    a timezone onto a fixture time is guessing, and every comparison downstream
    is against an aware ``now``.
    """
    from datetime import datetime

    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def espn_clock_says_not_started(competition: dict[str, Any], now: Any) -> bool:
    """Does an ``upcoming`` competition's own clock put play after ``now``?

    The one question the demotion, the hold stamp and the contradiction needle
    all ask, answered once so the three cannot drift apart.

    ═══ A TBD PLACEHOLDER IS NOT A START, BUT IT IS STILL A DAY (#9756) ═══

    ESPN writes an unscheduled fixture at midnight ET of the day it is listed
    for (``2026-10-01T04:00Z`` = "some time on Oct 1"). That instant must never
    be *written* as a start (#3829/#4344, the ``commence_time`` guard below),
    but while it is still in the FUTURE it says something true: ESPN has put
    the match on a later day, not today's court. Reading it as silence left
    17 China/Japan Open rows (Alcaraz v Michelsen, 15320475) badged LIVE from
    02:00Z 9/30 on an Odds API session stamp, while their ESPN anchors all read
    ``STATUS_SCHEDULED``, TBD, Oct 1. No demotion and no marker meant the 60s
    clock promoter had nothing to honour.

    The one shape where this is early is an Asian or Oceanian day session, which
    can begin a few hours before midnight ET of its local date (Beijing 11:00 is
    03:00Z, an hour before the placeholder). ESPN itself is the backstop there:
    the moment it reports play, the competition arrives ``in_progress`` (its own
    state, or games on its board via ``play_refutes_upcoming``), which promotes
    the row and retracts the hold in the same pass. A placeholder already in the
    PAST says nothing and is still ignored: the day has begun, and a fixture
    ESPN never timed may be on court.
    """
    espn_start = parse_espn_moment(competition.get("date"))
    return espn_start is not None and now is not None and espn_start > now


def authority_write(
    *,
    our_status: Optional[str],
    our_completed_at: Any,
    our_commence_time: Any,
    competition: dict[str, Any],
    now: Any = None,
    our_commence_time_source: Optional[str] = None,
    our_sources: Any = None,
    our_home_score: Any = None,
    our_away_score: Any = None,
) -> dict[str, Any]:
    """What the authority changes on an anchored tennis row — changes only.

    Returns a dict of the columns that must move, empty when the row already
    agrees.  Pure, so the whole write policy is testable without a database and
    without a network.

    ═══ ASYMMETRIC ON PURPOSE ═══

    Every write here is driven by a POSITIVE statement from the authority, and
    the one direction that is only ever reported is the one where the
    authority's silence could be wrong:

    * ``in_progress`` -> ``status='live'`` **and ``completed_at=None``.**
      The revoke is the clause that did not exist anywhere in this codebase:
      ``completed_at`` was only ever written, never cleared, so nothing could
      say *the authority reports this match in progress, so the close was
      wrong.*  It is safe precisely because ``in_progress`` here has lane1/054's
      ``play_refutes_upcoming`` folded in — a game on the board, not an inferred
      clock.  ESPN's ``in`` flag with no game on the board and ESPN's own start
      still ahead writes nothing (#12258).
    * ``decided`` -> ``status='completed'``, and only when the row is not
      already settled **and the format does not refute the result** (#5987 —
      :func:`result_refuted_by_format`; a best-of-five cannot be won in two
      sets, and ESPN published exactly that for half an hour during the
      2026 US Open men's final).  ``closed`` and ``completed`` are both settled and
      churning one into the other would rewrite history for no reader.
      ``completed_at`` is deliberately NOT invented from ESPN's ``date``, which
      is the match's START: a plausible-looking end time is the value nothing
      ever questions (gotcha #22).  Setting the status is enough —
      ``_transition_event_statuses_impl`` already fills a missing
      ``completed_at`` from the last real post-commence snapshot.
    * ``upcoming`` alone -> **status is not touched.**  A match that has
      genuinely not begun and a match whose first game ESPN has not published
      yet are the same read, and demoting ``live`` on that read would blank a
      real live card.
    * ``upcoming`` **with a real start still in the future** -> ``scheduled``,
      and any completion cleared.  THIS one is not silence: a match ESPN says
      begins in 37 minutes has not begun, and that is a statement, not an
      absence.  It cannot fire on a scoreboard merely lagging a match already
      under way, because such a fixture's scheduled start is in the PAST.
      Measured 2026-09-02T22:22Z: ESPN had 11 US Open singles in play and we
      called 14 live — one already decided, and two (Wu Yibing v Duckworth,
      Navone v Berrettini) both scheduled for 23:00Z with no games on the board.
      A **TBD placeholder still in the future** counts too (#9756): it is not a
      start, but it is the day ESPN lists the match for, and that day has not
      arrived — see :func:`espn_clock_says_not_started`.
    * An unknown ``state`` writes nothing at all (gotcha #53).

    ``win_probability_sources`` carries the #5324 authority marker so the write
    SURVIVES the 60s clock promoter — a status-only demotion buys one minute.
    Stamped on the observation rather than on the status change (CERT-2782), so
    a repeated ``upcoming`` pass refreshes rather than expires it; retracted
    only by positive play, never by silence.

    ``commence_time`` is corrected from ESPN's own clock whenever ESPN has a
    real one — that is the half of #2550 the renderer cannot reach, since a
    stale start time is stale in the database.  Two guards: the TBD placeholder
    (midnight ET, ESPN's stand-in for "some time that day") is never written,
    and a correction that would push the start PAST a recorded completion is
    refused, because that inversion is gotcha #46 and manufacturing it here
    would trip the audit that hunts for it.  And a match ESPN reports in play or
    decided is never given a start still in the future (#12258): it has begun,
    so that date is a later session or a listed time it beat.

    ═══ THE CORRECTION CARRIES ITS OWN PROVENANCE (#5971) ═══

    A ``commence_time`` write emits ``commence_time_source='espn'`` WITH the
    value, and refuses outright when StatPal set the start.  Both halves are
    what the main ESPN board loop has always done
    (``espn_helpers._apply_espn_event``, twice); this function wrote the value
    and left the stamp, which is the #5324 shape on a second column — tennis
    reaching a different function and never adopting what the board learned.

    THE STAMP IS NOT BOOKKEEPING, IT IS THE WHOLE FIX.
    ``event_registry.commence_time_write_authorized`` ranks ``espn`` (3) above
    ``odds_api`` (1), but it reads the ROW's stamp, not the value's real origin.
    So a row holding ESPN's clock under an ``odds_api`` stamp is one The Odds
    API is still entitled to revise — ``same_record_revision``, a provider
    correcting its own record (q066b) — and it does, every poll, back to the
    session-start default it published before an order of play existed.  Two
    writers, each individually correct, and the row ping-pongs.

    MEASURED on the 2026-09-13 US Open men's final (event 15310688, anchored
    ``espn_id`` 182677): ``commence_time`` went 18:00:00 → 18:15:00 → 18:00:00
    → 18:15:00 → 18:13:40 in seventeen minutes, and the row was read at 19:2xZ
    holding ESPN's 18:13:40 under ``commence_time_source='odds_api'`` — the
    value and its provenance disagreeing is the defect, visible from the row
    alone with no ground truth.  Reader cost: the ``Since Start`` chart filters
    on ``commence_time``, so the first twelve minutes of a Grand Slam final
    silently left the window while the match was still being played (#5971,
    found by ux/1239), and every "before kickoff" guard inherited it.

    The StatPal refusal is currently INERT for tennis — 0 of the 1,102 tennis
    rows carrying a start in the last three days are stamped ``statpal``
    (census 2026-09-13 19:2xZ) — and is written anyway because without it this
    change would newly hand ESPN a column it has never held here: before the
    stamp, an ESPN correction over a StatPal start left ``statpal`` in place,
    and after it the stamp would move.  Matching the sibling keeps that
    decision where it already is rather than making it silently in passing.
    """
    state = competition.get("state")
    changes: dict[str, Any] = {}

    if state == "in_progress":
        # IN PLAY BY ESPN'S FLAG ALONE, BEFORE ESPN'S OWN START (#12258). With no
        # game on the board and its own clock still ahead, the board contradicts
        # itself, and the flag is not play: nothing is written until a game is on
        # the board or that start has passed. A game on the board is play
        # whatever the clock says (lane1/054), and is not held here.
        if competition.get("sets_with_play") == 0 and espn_clock_says_not_started(
            competition, now
        ):
            return {}
        if our_status != "live":
            changes["status"] = "live"
        if our_completed_at is not None:
            changes["completed_at"] = None
        # POSITIVE PLAY RETRACTS THE HOLD, and only positive play may (#5324).
        _cleared = clear_authority_not_started(our_sources)
        if _cleared is not our_sources:
            changes["win_probability_sources"] = _cleared
    elif state == "decided":
        # A RESULT THE FORMAT REFUTES IS NOT A RESULT (#5987). Nothing at all is
        # written from a `decided` a best-of-five cannot have produced — not the
        # status, and not the clear, because both act on a claim the payload
        # contradicts by itself. See `result_refuted_by_format` for the three
        # shapes it is careful to let through.
        if not result_refuted_by_format(competition):
            if our_status not in SETTLED_STATUSES:
                changes["status"] = "completed"
            # A match with a result began. Leaving "has not begun" on a settled
            # row would be a claim contradicted by the row beside it.
            _cleared = clear_authority_not_started(our_sources)
            if _cleared is not our_sources:
                changes["win_probability_sources"] = _cleared
    elif state == "upcoming":
        # NOT YET PLAYED, AND ESPN SAYS SO WITH A CLOCK RATHER THAN A SILENCE.
        # A real start still in the future counts, and so does a TBD day still
        # in the future (#9756, `espn_clock_says_not_started`). A row cannot
        # be live, or complete, before it begins.
        if espn_clock_says_not_started(competition, now):
            if our_status == "live":
                changes["status"] = "scheduled"
            if our_completed_at is not None:
                changes["completed_at"] = None

            # ── THE STATUS ALONE DOES NOT SURVIVE HERE EITHER (#5324) ──
            #
            # `_transition_event_statuses_impl` runs on the same 60s realtime
            # beat and promotes `scheduled` + `commence_time <= now` straight
            # back to `live`, so a demotion that writes only the status buys one
            # minute. The main ESPN board loop learned this at CERT-2777 and
            # stamps the authority's statement into the JSONB mirror, where the
            # promoter honours it (`authority_not_started_holds`). Tennis went
            # through this function instead and never adopted the marker, so the
            # sport whose starts slide most was the one sport the hold could not
            # reach: measured on the 2026-09-13 US Open men's final (event
            # 15310688, anchored `espn_id` 182677), the row read `live` 0-0 from
            # 18:00:00Z while ESPN said STATUS_SCHEDULED, was demoted at
            # 18:10:33Z, and was re-promoted by the clock at 18:15:38Z with ESPN
            # still saying STATUS_SCHEDULED. The page carried a LIVE badge and a
            # "Since Start" chart over a match nobody had served in.
            #
            # STAMPED ON THE OBSERVATION, NOT ON THE STATUS CHANGE. The second
            # consecutive `upcoming` pass has nothing left to demote, and
            # CERT-2782 is on record that treating "no demotion" as "the
            # authority stopped saying it" is what deletes the marker the first
            # pass wrote and restores the flicker with a period of two passes.
            # A repeated positive observation REFRESHES the stamp, which is also
            # what keeps the hold alive past its TTL for a start that slides a
            # long way — 18:00 to 18:05 to 18:15 on this very specimen.
            #
            # Gated on THE ONE DEFINITION of play (`play_evidence`), the same
            # question the demotion, the promoter's hold and the clear all ask.
            # Five sites now, and they agree structurally rather than by
            # convention: two tasks that disagree by a field is how a row starts
            # ping-ponging, which is this defect.
            if now is not None and not play_evidence(
                our_home_score, our_away_score
            ):
                changes["win_probability_sources"] = stamp_authority_not_started(
                    our_sources, now
                )
    elif state is None:
        return {}

    if (
        not competition.get("start_is_tbd")
        # The registry's start-time ranking (#8653): ESPN may replace this start
        # unless a provider it does not outrank set it — the same call
        # `espn_helpers` makes at both of its write sites and `anchor_schedule`
        # makes as REFUSED_OUTRANKED. Asked before the clock so a refused row is
        # not merely un-stamped but untouched.
        and provider_may_set_start(
            our_commence_time_source, COMMENCE_SOURCE_ESPN
        )
    ):
        espn_start = parse_espn_moment(competition.get("date"))
        if espn_start is not None:
            moved = (
                our_commence_time is None
                or abs((espn_start - our_commence_time).total_seconds())
                > COMMENCE_DRIFT_TOLERANCE_SECONDS
            )
            # The completion this row will HOLD once these changes land — so a
            # revoke in the same pass does not make the inversion guard refuse
            # a correction that is no longer an inversion.
            completion = changes.get("completed_at", our_completed_at)
            inverts = completion is not None and espn_start > completion
            # A MATCH ESPN SCORES HAS BEGUN, SO A DATE OF ITS STILL AHEAD IS NOT
            # ITS START (#12258). ESPN moves the rest of a suspended match to the
            # session it resumes in: Kabbaj v Blinkova (15342993) and Andreescu v
            # Tubello (15343148) were the only matches of their round not played
            # on Nov 6, and ESPN dated both to the next day. And a listed time can
            # sit hours behind a match already under way (lane1/054's Taberner v
            # Bergs). Writing either onto a row in play made it live before its
            # own start, and the Flow Sentinel found both at 07:31Z on Nov 7,
            # 2.5 h and 7.5 h ahead. Once that date has passed it is a time the
            # match was being played at, and the correction proceeds as before.
            ahead_of_play = state in SCORED_STATES and now is not None and espn_start > now
            if moved and not inverts and not ahead_of_play:
                changes["commence_time"] = espn_start
                # NEVER WITHOUT THE VALUE, AND NEVER THE VALUE WITHOUT IT
                # (#5971). Emitted from the same branch for the same reason
                # `anchor_schedule` gives: the provenance column is only worth
                # anything if the thing that sets the value also sets it.
                changes["commence_time_source"] = COMMENCE_SOURCE_ESPN

    return changes


#: Why the authority declined to write a score. Every one is a sentence about
#: THIS fixture that a person can act on, and none of them is "no score".
SCORE_NOT_PLAYED = "not-played"
SCORE_NO_LINE = "no-line"
SCORE_ORIENTATION_UNRESOLVED = "orientation-unresolved"
SCORE_NOT_A_COMPLETED_RESULT = "not-a-completed-result"

#: The two ESPN states that entitle the authority to state a score at all.
#: ``upcoming`` does not: a match nobody has started has no score, and the
#: refusal is named (``not-played``) rather than silent.
SCORED_STATES = ("in_progress", "decided")

#: How many sets the winner of a COMPLETED tennis match holds. Best-of-three and
#: best-of-five, and nothing else — the whole legality test in one tuple.
#:
#: Measured over all 377 ``STATUS_FINAL`` competitions on the US Open board
#: 2026-09-03T04:0xZ, the winner's set count under
#: :func:`espn_tennis.competition_sides` is 2 or 3 without exception, and the
#: winner leads in 377 of 377::
#:
#:     (2,0) 196   (2,1) 102   (3,0) 34   (3,1) 28   (3,2) 17
#:
#: THE TEST IS "COULD A MATCH HAVE ENDED HERE, WITH THIS WINNER AHEAD" — not
#: "did it go the distance", and the 7 non-final decided competitions on that
#: same board are what makes the difference legible. Replayed through
#: :func:`authority_score`, they split 6 / 1::
#:
#:     184685  RETIRED   7-5, 6-7      sets 1-0 for the side that LOST    refused
#:     184599  RETIRED   4-6, 7-5, 3-1 sets 1-1                           refused
#:     184686  RETIRED   6-4, 4-6, 0-5 sets 1-1                           refused
#:     184661  RETIRED   6-4, 3-0      sets 1-0, winner ahead but at 1    refused
#:     184744  RETIRED   0-5           sets 0-0                           refused
#:     184769  WALKOVER  no line at all                                   refused (`no-line`)
#:     182706  RETIRED   7-6, 6-4, 3-0 sets 0-2, winner already had two   WRITTEN
#:
#: The last one is the point of stating the rule this way. Sweeny had the match
#: won two sets to none when Moutet retired in the third; ``0-2`` is true, names
#: the right winner, and refusing it would be refusing a real result because of
#: how it ended. The six above it are refused because ESPN awards an abandoned
#: set to NOBODY, so the count can put the loser ahead (184685) or tie a match
#: somebody advanced from — and writing ``1-0`` for the player who lost is the
#: inverted-winner defect gotcha #21 exists about, arriving through a column
#: nothing downstream doubts.
COMPLETED_WINNER_SET_COUNTS = (2, 3)


def settled_tennis_score_is_impossible(*, home_score: Any, away_score: Any) -> bool:
    """Could a completed tennis match have ended on the set score OUR row holds?

    The same legality rule :func:`authority_score` applies to an ESPN
    competition, asked of a stored row instead — and it reads
    :data:`COMPLETED_WINNER_SET_COUNTS`, the constant that rule is written
    against, rather than restating ``(2, 3)`` a second time.  One rule, one
    place to change it.

    ═══ WHY IT IS THE SAME RULE ASKED TWICE ═══

    :func:`authority_score` is the rule applied at the moment the AUTHORITY
    speaks, and it works: measured on production 2026-09-16 over all 720 settled
    tennis rows carrying a score, **0 of the 254 anchored rows hold an illegal
    one**.  It has no reach at all to the rest.  The authority channel runs only
    through an ``espn_id`` (#2772), so the three other writers that can put a
    number in that column — the Odds API scores feed, the two staleness nets
    that settle a row around whatever it was carrying — are judged by nothing.
    All **26** illegal rows are unanchored, and they are unanchored 26 of 26.

    ═══ WHAT COUNTS AS IMPOSSIBLE ═══

    A completed match's score is SETS won.  The winner holds 2 or 3 and leads,
    so a legal stored pair is exactly ``max in (2, 3)`` with the two unequal.
    Measured over those same 720 rows, the split is clean::

        LEGAL    0-2 197 · 2-0 159 · 1-2 109 · 2-1 104 · 3-0 34 · 1-3 22
                 3-1 22 · 0-3 19 · 2-3 16 · 3-2 12            = 694
        ILLEGAL  0-0 11 · 1-0 8 · 1-1 4 · 0-1 3                =  26

    ``0-0`` is the headline and it is not the whole class.  ``1-0`` is a
    mid-match score frozen by whichever poll happened last — the defect named
    beside ``15293702`` in :func:`authority_score`'s own docstring — and ``1-1``
    says a match both players led.  A reader cannot tell any of the four from a
    result; each is a sentence we cannot support.

    **The caller owes the status.**  This function judges a SCORE and knows
    nothing about when it is entitled to.  ``1-0`` is exactly what a live second
    set looks like and exactly what a suspended match truthfully holds, so a
    caller that asks this question of anything but a row asserting a FINAL is
    deleting true numbers — see the arm in
    ``espn_sync._transition_event_statuses_impl`` and its
    ``TENNIS_STATUSES_CLAIMING_A_RESULT``.

    A missing half is not an illegal score — there is no claim to refute — so a
    ``None`` on either side returns ``False`` rather than raising or guessing.
    """
    if home_score is None or away_score is None:
        return False
    try:
        home = int(home_score)
        away = int(away_score)
    except (TypeError, ValueError):
        # A non-numeric score is not a set count, so it is not a legal one
        # either. Named rather than swallowed: the column is an integer and
        # anything else arriving here is a finding of its own.
        return True
    if home < 0 or away < 0:
        return True
    return not (max(home, away) in COMPLETED_WINNER_SET_COUNTS and home != away)


#: The statuses in which a tennis row's score is a claim about a FINISHED match,
#: and so the only ones the illegal-score rule is allowed to reach.
#:
#: 🔴 ``suspended`` IS DELIBERATELY ABSENT, and it is the one entry whose absence
#: has to be argued rather than assumed — `FUTURE_SETTLED_STATUSES` in
#: ``espn_sync`` includes it and this does not. A suspended tennis match holding
#: ``1-0`` is holding a TRUE partial score: CERT-752's six US Open matches were
#: suspended mid-match at ``0-1, 2-1, 1-2, 0-0`` and ESPN had all six scheduled
#: to resume that afternoon. Those numbers are the whole content of the "Live &
#: Paused" card. A rule that judged them by the completed-match set counts would
#: delete the score of every paused match on the site, which is the opposite
#: ship. ``live`` and ``scheduled`` are absent for the same reason and need no
#: argument.
#:
#: DEFINED HERE, NOT IN ``espn_sync``, since CERT-2958. It began beside the
#: withdrawal arm because that was its only reader; the Odds API score writer is
#: now a second one, and a constant that says WHICH STATUSES CLAIM A RESULT
#: belongs beside the rule that judges the claim, not inside one of the two
#: tasks that asks it. ``espn_sync`` imports it and re-exports it under its own
#: name, so every existing reader and test still resolves.
TENNIS_STATUSES_CLAIMING_A_RESULT = ("completed", "closed")


def tennis_final_score_write_is_refused(
    *,
    sport_key: Any,
    event_status: Any,
    home_score: Any,
    away_score: Any,
    stored_home_score: Any = None,
    stored_away_score: Any = None,
) -> bool:
    """May this writer leave THIS score on a tennis row asserting a FINAL?

    CERT-2958, and the other half of #2772. The withdrawal arm in
    ``espn_sync._transition_event_statuses_impl`` nulls an impossible settled
    tennis score once every 60 seconds; the Odds API scores feed
    (``odds_polling``) writes ``status='completed'`` and a score **in the same
    update**, every five minutes, and its only deferral —
    :func:`~app.utils.game_pairing.clockless_write_defers_to_authority` — is
    ``status == "live" and bool(espn_id)``, so it returns ``False`` for a
    completed row with or without an anchor. A cleanup and an unrefused writer
    is a race the reader can lose: the lie is visible for up to a minute, every
    five minutes, and the cleanup only ever arrives second.

    So the same judgment is asked at the write boundary, and this is the
    predicate that asks it. **The rule is not restated** — it reads
    :func:`settled_tennis_score_is_impossible`, which reads
    :data:`COMPLETED_WINNER_SET_COUNTS`. One rule, one place to change it, now
    enforced at both ends.

    ═══ WHY EACH CONDITION IS LOAD-BEARING ═══

    * **Tennis only.** The set-count rule is a statement about tennis and
      nothing else. ``0-0`` is an ordinary, true final in soccer — 634 settled
      soccer rows hold one — so a rule that reached them would delete real
      results. Keyed on the sport, not on how the row was written.
    * **A FINAL only.** :func:`settled_tennis_score_is_impossible` judges a
      SCORE and says in its own docstring that the caller owes the status.
      ``1-0`` is exactly what a live second set looks like and exactly what a
      suspended match truthfully holds, so this reads
      :data:`TENNIS_STATUSES_CLAIMING_A_RESULT` — the same tuple the withdrawal
      arm reads — rather than restating ``("completed", "closed")``.
    * **The EFFECTIVE status, which is the caller's job to pass.** In
      ``odds_polling`` the computed ``event_status`` is ``None`` whenever this
      pass is not changing the status, and a row that is ALREADY ``completed``
      would then slip through a check that only read the computed value. The
      caller passes ``event_status or event_obj.status``.

    Returning ``True`` means **decline the score half of this write**. It never
    means decline the status: a match that finished, finished. The honest
    rendering of a score we cannot support is no score — the same trade the
    withdrawal arm makes, and the reason it leaves ``status`` and
    ``completed_at`` alone.

    ═══ IT JUDGES THE POST-WRITE PAIR, NOT THE PAYLOAD (CERT-2963) ═══

    🔴 THE SECOND RACE, AND THE ONE THAT LOOKED CLOSED. The writer stores each
    side INDEPENDENTLY — ``if home_score is not None`` and ``if away_score is
    not None`` are two separate statements — so a payload carrying only one side
    lands on top of whatever the row already holds. Asking this question of the
    PAYLOAD therefore answers about a score that will never exist:

        stored ``2-0`` (legal) + incoming ``home=1, away=None``
            → payload judged: one side is None, so "not a claim", ALLOWED
            → actually stored: ``1-0``, which this module's own rule calls
              impossible.

    So the pair judged is ``incoming if not None else stored``, on each side
    independently — the value the row will HOLD once this write lands. Exactly
    the same correction as the effective-status one above, applied to the
    column instead of the state.

    This is also why a one-sided write is not simply refused. A legal
    correction arrives in precisely that shape: stored ``2-0`` plus an incoming
    ``away=1`` is the true final ``2-1`` and must go through, and a one-sided
    write onto a row whose other half is still NULL leaves a half-claim the
    withdrawal arm deliberately ignores (its recall requires both sides
    non-null). Refusing the shape rather than the RESULT would delete real
    results to stop a defect the result test already stops.

    A write carrying neither side is not a write, so it is never refused — it
    would otherwise count a refusal on a pass that touched nothing, and the
    counter is the only way to tell this guard holding from tennis being out of
    season.

    A ``None`` surviving on either side of the effective pair is not a claim and
    cannot be refused; that falls out of
    :func:`settled_tennis_score_is_impossible` returning ``False``.
    """
    if home_score is None and away_score is None:
        return False
    if not str(sport_key or "").startswith("tennis"):
        return False
    if event_status not in TENNIS_STATUSES_CLAIMING_A_RESULT:
        return False
    return settled_tennis_score_is_impossible(
        home_score=home_score if home_score is not None else stored_home_score,
        away_score=away_score if away_score is not None else stored_away_score,
    )


#: The four tournaments whose men's singles main draw is played over five sets,
#: as :func:`board_tournaments` tokens.  Roland Garros is carried under both of
#: the names ESPN has used for it.
GRAND_SLAM_TOKENS = frozenset(
    {"usopen", "wimbledon", "australianopen", "frenchopen", "rolandgarros"}
)

#: The one draw that is ever best-of-five, and ESPN's prefix for the rounds of
#: it that are NOT — qualifying is best-of-three at every Slam.
BEST_OF_FIVE_DRAW = "mens-singles"
QUALIFYING_ROUND_PREFIX = "qualifying"

#: ESPN's word for a result that ran its full distance.  Every OTHER post word
#: it publishes — ``STATUS_RETIRED``, ``STATUS_WALKOVER`` and their kin — is a
#: match that ended early, where the set count is legitimately short and
#: :func:`result_refuted_by_format` must not fire.
CLEAN_FINAL_STATUS_NAME = "STATUS_FINAL"


def _fold_token(text: Any) -> str:
    """``"US Open"`` -> ``usopen``.  The comparable form of a tournament name."""
    return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


def sets_to_win(competition: dict[str, Any]) -> int:
    """How many sets the winner of THIS match must hold — 3, or 2.

    Best-of-five is not a property of the draw.  ESPN's ``mens-singles``
    grouping at a Slam carries the best-of-five main draw and the
    best-of-three qualifying in one list, and on the 2026-09-13 US Open board
    the two populations separate exactly, with no exception either way::

        Round 1/2/3/4, QF, SF      124 STATUS_FINAL   winner held 3 sets  124/124
        Qualifying 1st/2nd/Final   107 STATUS_FINAL   winner held 2 sets  107/107

    So the round is part of the question, and **its absence answers 2**.  A
    payload that carries no round is silence about the distance, and the only
    refusal this number feeds (:func:`result_refuted_by_format`) must never
    fire on silence: reading a missing round as main draw would refuse all 107
    real qualifying results to catch one glitch.
    """
    round_name = str(competition.get("espn_round") or "").strip().lower()
    if (
        str(competition.get("draw") or "") == BEST_OF_FIVE_DRAW
        and _fold_token(competition.get("event_name")) in GRAND_SLAM_TOKENS
        and round_name
        and not round_name.startswith(QUALIFYING_ROUND_PREFIX)
    ):
        return 3
    return 2


def result_refuted_by_format(competition: dict[str, Any]) -> bool:
    """Does this ``decided`` competition refute itself? — #5987.

    ═══ THE DEFECT: A CHAMPION CROWNED AT TWO SETS TO LOVE ═══

    On 2026-09-13 ESPN's board briefly published the US Open men's singles
    FINAL (competition ``182677``) as a completed result while the third set
    was being played.  We took it: at 20:21Z ``/events/15310688`` read
    ``Final · Zverev WON · 6-3, 7-6 · 2 – 0``, the full settled treatment
    fired, and the row healed itself only ~30 minutes later when the board went
    back to ``in`` and the revoke clause above pulled it live again (ux/1240).
    ESPN was reading ``STATUS_IN_PROGRESS · 3rd Set · 6-3 7-6 4-5`` when this
    was written.

    **No ground truth is needed to catch it.**  A best-of-five match cannot be
    WON in two sets, so the payload contradicts itself, and a rule that reads
    the row alone is one that also fires the first time rather than after a
    second opinion arrives (:func:`state_contradiction` reports; this refuses).

    ═══ THE THREE THINGS IT IS CAREFUL NOT TO REFUSE ═══

    ``STATUS_RETIRED`` / ``STATUS_WALKOVER``  A real result that ended early.
        Sweeny was two sets up when Moutet retired in the third and the match
        is genuinely over at ``2-0``; refusing it would leave a finished match
        reading ``live`` to spare a glitch.  ESPN names the difference and this
        reads the name rather than guessing from the count — the whole reason
        ``status_name`` now travels with the competition.
    A best-of-three draw at two sets.  ``sets_to_win`` is 2 for the women's
        draw, for doubles, for every tour event and for Slam QUALIFYING, which
        is 107 of the 231 men's singles finals on one US Open board.
    Silence.  No winner flag, no set line at all, or no round to say which
        distance this was — none of those is evidence of anything (gotcha #53).
        Every one of them returns ``False`` and the write proceeds as before.

    Pure, and deliberately NOT folded into :func:`authority_score`: that rail
    asks whether a SCORE may be written and is already right here — ``2-0`` is
    exactly what the live card wants while the third set is played.  What must
    not be written is the word FINAL, which is a status.
    """
    if competition.get("state") != "decided":
        return False
    if str(competition.get("status_name") or "") != CLEAN_FINAL_STATUS_NAME:
        return False

    sides = competition.get("sides") or []
    winners = [side for side in sides if side.get("winner")]
    if len(winners) != 1:
        return False
    if not any(side.get("games") for side in sides):
        return False

    return int(winners[0].get("sets_won") or 0) < sets_to_win(competition)


def orient_sides(
    ours: list[str], sides: list[dict[str, Any]]
) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    """Which ESPN side is OUR home, and which is our away? — or ``None``.

    Returns ``(home_side, away_side)``.  ESPN publishes its own ``homeAway`` on
    every competitor and it is deliberately NOT read: ours comes from the Odds
    API and the two orderings are independent, so trusting ESPN's would silently
    reverse a score on every fixture the two happen to disagree about.

    THE TEST IS WHICH ORIENTATION FITS BETTER, NOT WHETHER BOTH NAMES MATCH.
    Both matching is the ordinary case (112 of the 123 already-scored US Open
    rows), but a real class resolves on ONE name and must not be thrown away:
    ``Aleksandr``/``Alexander`` Shevchenko and ``Caty``/``Catherine`` McNally
    defeat :func:`player_names.names_agree` outright, while their opponents
    agree cleanly.  With two sides and one of them taken, the other is forced —
    the same elimination that makes ``pairing_anchors`` (pass 3) sound, and it
    is sound here for the same reason: the ANCHOR has already established that
    this competition is this match.

    ``None`` when the two orientations fit equally well — including the case
    where nothing matches at all.  A tie is not a coin to flip: a reversed score
    is worse than no score, because a blank is visibly missing and a reversed
    one is confidently wrong.
    """
    if len(ours) != 2 or len(sides) != 2 or not all(ours):
        return None
    straight = sum(
        1 for i in (0, 1) if names_agree(ours[i], sides[i].get("name") or "")
    )
    crossed = sum(
        1 for i in (0, 1) if names_agree(ours[i], sides[1 - i].get("name") or "")
    )
    if straight > crossed:
        return sides[0], sides[1]
    if crossed > straight:
        return sides[1], sides[0]
    return None


def authority_score(
    ours: list[str], competition: dict[str, Any]
) -> dict[str, Any]:
    """The set score ESPN states for this match, in OUR home/away order.

    Returns ``{home_score, away_score, reason}``; the scores are ``None``
    whenever ``reason`` is set, and ``reason`` is ``None`` on a write.  Pure, so
    every rule below is checkable against a saved payload.

    ═══ WHY THIS EXISTS: 37 FINALS PRINTING NOTHING ═══

    Measured on production 2026-09-03T04:2xZ, over the 202 tennis rows that
    carry an ESPN anchor:

        decided / our row `completed` / scored   123   agree with ESPN: 112
        decided / our row `closed`    / BLANK     37
        upcoming / `scheduled`       / blank      42

    The 37 are real, played, first-round US Open matches — Alcaraz beat
    Safiullin 6-4, 6-4, 6-4 — that a wall-clock staleness net closed on an Odds
    API session-start default before any source published a result, and nothing
    has been able to fill since: ``authority_write`` corrects state and
    ``commence_time`` and has never written a score.  Searching "Safiullin" on
    the site returns seven cards that say **FINAL** with no score and no winner
    on any of them.

    The one disagreement in the 123 is the other half of the same gap:
    ``15293702`` Jović v Frech holds ``1-0``, a mid-match score frozen by
    whichever poll happened to be last, where ESPN says the match finished 2-0.
    The authority outranks a score feed (§R rung 1 over rung 3), so a
    ``decided`` competition overwrites rather than merely fills.

    ═══ AND THE FOUR REFUSALS, WHICH ARE THE POLICY ═══

    ``not-played``               ESPN has this fixture as upcoming, or in a
                                 state we have no word for.  Nothing happened
                                 yet; there is nothing to say.
    ``no-line``                  in play or decided, and not one set line on the
                                 board.  The walkover shape (competition 184769:
                                 a winner flag, no ``linescores`` at all) and the
                                 first seconds of a match.
    ``orientation-unresolved``   we cannot tell which of our two players is
                                 which of ESPN's — see :func:`orient_sides`.
    ``not-a-completed-result``   ESPN calls it decided and no completed match
                                 could have ended on this set count with this
                                 winner: 5 of the 6 retirements on the board,
                                 where the abandoned set is awarded to nobody
                                 and the count can name the LOSER as ahead.  The
                                 sixth IS written — see
                                 :data:`COMPLETED_WINNER_SET_COUNTS`.

    An in-progress match is deliberately held to none of the legality rules.
    ``1-0`` is exactly what a live second set looks like, and refusing it would
    be refusing the very thing the live card wants.
    """
    blank = {"home_score": None, "away_score": None}

    if competition.get("state") not in SCORED_STATES:
        return {**blank, "reason": SCORE_NOT_PLAYED}

    sides = competition.get("sides") or []
    oriented = orient_sides(ours, sides)
    if oriented is None:
        return {**blank, "reason": SCORE_ORIENTATION_UNRESOLVED}
    home, away = oriented

    if not (home.get("games") or away.get("games")):
        # NO LINE AT ALL. Not zero-zero — unpublished. The two are the same
        # silence to a reader and only one of them is a score (gotcha #53).
        return {**blank, "reason": SCORE_NO_LINE}

    home_sets = int(home.get("sets_won") or 0)
    away_sets = int(away.get("sets_won") or 0)

    if competition.get("state") == "decided":
        winner_sets, loser_sets = (
            (home_sets, away_sets) if home.get("winner") else (away_sets, home_sets)
        )
        decided_by_someone = bool(home.get("winner")) != bool(away.get("winner"))
        if (
            not decided_by_someone
            or winner_sets not in COMPLETED_WINNER_SET_COUNTS
            or winner_sets <= loser_sets
        ):
            return {**blank, "reason": SCORE_NOT_A_COMPLETED_RESULT}

    return {"home_score": home_sets, "away_score": away_sets, "reason": None}


def authority_score_write(
    *,
    ours: list[str],
    our_home_score: Any,
    our_away_score: Any,
    competition: dict[str, Any],
) -> dict[str, Any]:
    """What the authority changes about the SCORE — changes only, plus the why.

    Returns ``{"changes": {...}, "reason": str | None}``.  ``changes`` is empty
    both when the authority declines to speak and when the row already holds
    what it says, and ``reason`` separates those two: a refusal names itself, an
    agreement is ``None``.

    Kept beside :func:`authority_write` rather than inside it on purpose.  That
    function's contract is "the columns that must move" and its guards are
    written against exactly that; a score refusal is a FINDING, not a column,
    and folding a reason into a changes dict would make the caller re-derive
    which keys are columns.  Both are pure and the task calls both.
    """
    verdict = authority_score(ours, competition)
    if verdict["reason"] is not None:
        return {"changes": {}, "reason": verdict["reason"]}

    changes: dict[str, Any] = {}
    if verdict["home_score"] != our_home_score:
        changes["home_score"] = verdict["home_score"]
    if verdict["away_score"] != our_away_score:
        changes["away_score"] = verdict["away_score"]
    return {"changes": changes, "reason": None}


#: Why the authority declined to state a GAMES line, on top of every reason
#: :func:`authority_score` can already give — the line rides the score, so those
#: are inherited verbatim and this is the only one that is its own.
LINE_RAGGED = "ragged-line"


def authority_games_line(
    ours: list[str], competition: dict[str, Any]
) -> dict[str, Any]:
    """The per-set GAMES line ESPN states, in OUR home/away order.

    Returns ``{"sets": [[home_games, away_games], ...], "home_games", "away_games",
    "reason"}``; ``sets`` is empty and the totals are ``None`` whenever ``reason``
    is set.  Pure, like everything else on this rail.

    ═══ THE LINE RIDES THE SCORE ═══

    The first clause is :func:`authority_score`, not a state check.  Both
    statements are about the same match on the same page — the hero prints the
    SET score this rail writes, the line prints the games under it — so a rule
    that let one through while refusing the other would put a set-by-set line
    beside a blank or stale hero and make the page argue with itself.  One
    verdict, one orientation, one read of one payload.

    That inherits the retirement policy deliberately.  Five of the six
    retirements on the 2026-09-03 board are refused a set score because ESPN
    awards the abandoned set to nobody (see
    :data:`COMPLETED_WINNER_SET_COUNTS`), and their games are real games that
    were really played — but printing ``6-4, 3-0`` under a hero with no result
    at all is the half-answer the refusal exists to avoid.  When those rows get
    a set score they get a line in the same pass, for free.

    ``ragged-line`` is the one refusal of its own: two sides reporting different
    numbers of sets is a mid-write read of the scoreboard, and pairing the
    common prefix would print a set the other player has not been credited with.
    :func:`espn_tennis.format_score` refuses the same shape for the same reason.
    A set whose value did not parse is already dropped by
    :func:`espn_tennis.competition_sides`, which is exactly what makes the
    length test able to see it.

    A doubles match that reaches a third set usually settles it with one
    ten-point tie-break (#12450).  Those numbers are points, so the sets are
    listed as the board prints them and no games TOTAL is claimed: both totals
    are ``None``, which every reader already treats as "not recorded".
    """
    blank: dict[str, Any] = {"sets": [], "home_games": None, "away_games": None}

    verdict = authority_score(ours, competition)
    if verdict["reason"] is not None:
        return {**blank, "reason": verdict["reason"]}

    # Re-orienting rather than threading the sides out of `authority_score`:
    # that function's contract is a set score and widening its return to carry
    # its intermediates would make every caller of it depend on this one. The
    # call is pure and the input is a dict already in memory.
    oriented = orient_sides(ours, competition.get("sides") or [])
    if oriented is None:  # pragma: no cover — authority_score refuses first
        return {**blank, "reason": SCORE_ORIENTATION_UNRESOLVED}
    home, away = oriented

    home_games = [int(g) for g in (home.get("games") or [])]
    away_games = [int(g) for g in (away.get("games") or [])]
    if len(home_games) != len(away_games):
        return {**blank, "reason": LINE_RAGGED}
    if not home_games:  # pragma: no cover — authority_score refuses `no-line`
        return {**blank, "reason": SCORE_NO_LINE}

    counts_games = competition.get("draw") not in DOUBLES_SLUGS or len(home_games) < 3
    return {
        "sets": [[h, a] for h, a in zip(home_games, away_games)],
        "home_games": sum(home_games) if counts_games else None,
        "away_games": sum(away_games) if counts_games else None,
        "reason": None,
    }


#: The key ``box_score_data`` holds a tennis line under. Named once, here,
#: because a writer and three readers spelling it themselves is how a column
#: grows two shapes.
BOX_SCORE_TENNIS_KEY = "tennis"

#: When we last CONFIRMED this line against ESPN's board — not when it last
#: changed. Only present while the match is in play; see :func:`games_line_write`.
LINE_OBSERVED_AT_KEY = "observed_at"

#: The one ESPN state that means "this match is on court right now".
IN_PLAY_STATE = "in_progress"


def line_value(stored: Any) -> Optional[dict[str, Any]]:
    """A stored tennis line with its freshness stamp removed — what MOVED.

    The stamp changes every pass; the line changes when somebody wins a game.
    Comparing the two shapes as one would make every row differ from itself on
    every cycle. Every movement test goes through here so that the writer and
    the tests cannot disagree about which keys are the value.
    """
    if not isinstance(stored, dict):
        return None
    return {k: v for k, v in stored.items() if k != LINE_OBSERVED_AT_KEY}


def games_line_write(
    *,
    ours: list[str],
    our_box_score_data: Any,
    competition: dict[str, Any],
    observed_at: Optional[datetime] = None,
) -> dict[str, Any]:
    """What the authority changes about the stored games line — or nothing.

    Returns ``{"box_score_data": dict | None, "reason": str | None, "moved":
    bool}``.  The dict is the WHOLE new column value, ready to assign; ``None``
    means leave the row alone, and ``reason`` separates a refusal (named) from
    an agreement (``None``), exactly as :func:`authority_score_write` does.
    ``moved`` says whether the LINE ITSELF changed, so a caller can keep
    counting movement separately from a freshness re-stamp.

    ═══ WHY ``box_score_data`` AND NOT A COLUMN OF ITS OWN ═══

    Because this IS the box score of a tennis match, on the column whose comment
    already says "populated after game completion", and because every other
    writer of it merges a key of its own (``scoring_plays``, ``players``) and
    every reader ``.get()``s only its own.  A new column would be a migration,
    and a migration is an attended merge (D45) for a value that needs no index,
    no constraint and no join.

    The merge is a NEW DICT, never a mutation of the one passed in: JSONB
    written through an in-place change of an existing dict is the silent no-op
    of gotcha #4, and a caller that assigns this return value cannot make that
    mistake.  A non-dict existing value is REPLACED rather than merged into —
    there is no shape to preserve, and refusing would strand the row forever.

    Freshness is the score's.  A line and the set score beside it are written in
    the same pass off the same payload, so a page can never show a line from one
    moment under a hero from another.

    ═══ ``observed_at``, AND THE RULE THAT USED TO FORBID IT (#3242) ═══

    This docstring used to end "there is deliberately no timestamp stored beside
    it, because a stamp nothing checks is a freshness claim nobody measured".
    That rule is right and it still holds; what changed is its precondition.
    There is now a reader — the hero games line prints the stamp's age, and past
    five minutes it says ``Stale`` — so the stamp is checked, by the person the
    number is for.

    It exists because the beat is ~10 minutes and the page did not say so.
    Measured on production 2026-09-05: ESPN published a match's first game at
    15:12 and our page showed it at 15:22, under a badge reading ``LIVE · 1s
    ago`` — which is the WIN-PROBABILITY write's age, a different quantity
    entirely, sitting next to a games count ten minutes behind it.

    Three things make this a stamp somebody can act on rather than decoration:

    * **It is an OBSERVATION time, not a change time.**  It is refreshed every
      pass that reads this match, whether or not the number moved, so it answers
      "when did we last confirm this with ESPN" — which is the reader's
      question.  A change time would print "8m ago" for a score we re-confirmed
      thirty seconds back.
    * **It is only written while the match is IN PLAY.**  A decided match's line
      is final and needs no freshness; stamping it every pass forever is exactly
      the "200 unchanged JSONB values every cycle" this function already refuses.
      The in-play population is 2-24 rows.
    * **A refused or unreached row is not stamped**, so its age keeps growing and
      the page says so.  That is the point: when the beat itself is starved
      (#3316 measured a 42.8-minute hole), the reader sees 42 minutes, not a
      confident number.  A stamp that could not go stale would prove nothing.

    ``observed_at`` is the caller's clock, never this function's — the rail is
    pure and a ``now()`` in here would make every test above clock-dependent
    (gotcha #44).  Omit it and nothing is stamped, which is what every caller
    that is not the live pass wants.

    Crucially it is EXCLUDED from the unchanged-line comparison below.  Folding
    a per-pass timestamp into the compared value would make every line differ
    from itself on every pass, turn ``line_writes`` from a count of movement
    into a count of rows, and reintroduce the write storm the comparison exists
    to prevent.  Movement and confirmation are two different events and the
    return value names both: ``moved`` is the first, a non-None
    ``box_score_data`` is either.
    """
    verdict = authority_games_line(ours, competition)
    if verdict["reason"] is not None:
        return {"box_score_data": None, "reason": verdict["reason"], "moved": False}

    line = {
        "sets": verdict["sets"],
        "home_games": verdict["home_games"],
        "away_games": verdict["away_games"],
        "source": "espn",
    }
    existing = our_box_score_data if isinstance(our_box_score_data, dict) else {}
    stored = existing.get(BOX_SCORE_TENNIS_KEY)
    moved = line_value(stored) != line

    if observed_at is not None and competition.get("state") == IN_PLAY_STATE:
        line = {**line, LINE_OBSERVED_AT_KEY: observed_at.isoformat()}

    if not moved and line.get(LINE_OBSERVED_AT_KEY) is None:
        # THE ROW ALREADY SAYS THIS, AND NOTHING NEW WAS OBSERVED. Returning
        # `None` rather than an identical dict keeps a 3-minute beat from
        # writing 200 unchanged JSONB values every cycle, and keeps
        # `line_writes` a count of MOVEMENT.
        return {"box_score_data": None, "reason": None, "moved": False}
    return {
        "box_score_data": {**existing, BOX_SCORE_TENNIS_KEY: line},
        "reason": None,
        "moved": moved,
    }


#: The tour segment in a tennis sport key: ``tennis_<tour>_<tournament>``.
TENNIS_TOURS = ("atp", "wta")


def tournament_token(sport_key: Any) -> Optional[str]:
    """``tennis_atp_us_open`` -> ``usopen``; ``tennis_atp`` -> ``None``.

    A sport key names a tournament only when it carries a segment PAST the tour.
    The three generic buckets — ``tennis_atp`` (1,450 rows in the 21-day window),
    ``tennis_other`` (626) and ``tennis_wta`` (399) — name none, and returning
    ``None`` for them is the point rather than a shortfall: see
    :func:`board_tournaments`.
    """
    if not isinstance(sport_key, str):
        return None
    parts = sport_key.split("_")
    if len(parts) < 4 or parts[0] != "tennis" or parts[1] not in TENNIS_TOURS:
        return None
    return "".join(ch for ch in "".join(parts[2:]).lower() if ch.isalnum()) or None


def board_tournaments(competitions: Iterable[dict[str, Any]]) -> set[str]:
    """The tournaments this scoreboard actually carries, as comparable tokens.

    ESPN's ``"US Open"`` folds to ``usopen``, which is what
    :func:`tournament_token` makes of ``tennis_atp_us_open``.
    """
    return {
        token
        for token in (_fold_token(c.get("event_name")) for c in competitions)
        if token
    }


def anchorable_sport_keys(
    sport_keys: Iterable[str], competitions: Iterable[dict[str, Any]]
) -> list[str]:
    """Which of our tennis buckets may be anchored against this board.

    ═══ WHY THE RAIL IS SCOPED TO TOURNAMENT BUCKETS (and this is the ship) ═══

    The obvious scope — every ``tennis%`` row in the window — is wrong, and
    measurably so.  Run over all in-window tennis rows on 2026-09-02, the
    matcher anchored 452 events onto 285 competitions: **319 of those events
    were contesting 152 competitions with a twin.**  Almost every contest is the
    same shape — a ``tennis_atp`` row and its ``tennis_atp_us_open`` twin are one
    match written twice — and under the at-most-one-event rule that contest
    anchors NEITHER, so the wide scope wins nothing and loses the tournament
    rows that are the point.

    Scoped to the buckets that NAME a tournament on the board, the same
    population is 194 events, 190 anchored, **zero contested**.

    The generic buckets are not abandoned; they are deferred to the twin
    cleanup, which is where a duplicate instance gets re-pointed rather than
    silently half-anchored (#2693 step 2).  A row that is one of two copies of a
    match does not become correct by acquiring an authority id — it becomes a
    violation of the invariant with an id on it.
    """
    named = named_board_tournaments(sport_keys, competitions)
    return [
        key for key in sport_keys
        if (token := tournament_token(key)) is not None and token in named
    ]


def named_board_tournaments(
    sport_keys: Iterable[str], competitions: Iterable[dict[str, Any]]
) -> dict[str, str]:
    """Our bucket's token -> the board tournament it names. Pure. #9563.

    ═══ WHY EQUALITY WAS NOT ENOUGH ═══

    ESPN prints a tournament under its sponsored title and the Odds API keys it
    by the plain one. ``"US Open"`` and ``"China Open"`` fold to exactly what
    ``tennis_atp_us_open``/``tennis_atp_china_open`` fold to, but on 2026-09-29
    ESPN's Tokyo event was ``"Kinoshita Group Japan Open Tennis Championships"``
    — ``kinoshitagroupjapanopentennischampionships``, never equal to
    ``japanopen``. So ``tennis_atp_japan_open`` named nothing on the board, its
    twelve rows never entered the pass, and the #9465 contest that labels a late
    tournament row onto the tour-week holder never saw them: Alcaraz v Michelsen
    printed a sportsbooks-only card in search while Kalshi and Polymarket sat on
    the ESPN-anchored row.

    So a bucket also names a board tournament whose token CONTAINS its own —
    the sponsor goes in front and "Tennis Championships" behind, and the plain
    name survives in the middle.

    ═══ AND WHAT IT REFUSES ═══

    Containment is looser than equality, so it only ever answers uniquely:

    * an exact match always wins, and is never displaced by a containing one;
    * a token contained in TWO board tournaments names neither;
    * a board tournament contained-matched by two DIFFERENT tokens is named by
      neither of them (the same token from both tours — ``tennis_atp_x`` and
      ``tennis_wta_x`` — is one token, as it always was).

    The pair key and :func:`within_tournament_window` still decide every match
    inside the tournament; this only decides which bucket's rows are read.
    """
    on_board = board_tournaments(competitions)
    tokens = {t for t in (tournament_token(k) for k in sport_keys) if t}
    named: dict[str, str] = {}
    contained: dict[str, str] = {}
    for token in tokens:
        if token in on_board:
            named[token] = token
            continue
        hosts = [b for b in on_board if token in b]
        if len(hosts) == 1:
            contained[token] = hosts[0]
    exact_hosts = set(named.values())
    host_counts: dict[str, int] = {}
    for host in contained.values():
        host_counts[host] = host_counts.get(host, 0) + 1
    for token, host in contained.items():
        if host not in exact_hosts and host_counts[host] == 1:
            named[token] = host
    return named


# ════════════════════════════════════════════════════════════════════════════
# THE TOUR WEEK (#2774): tournaments on the board that no bucket of ours names
# ════════════════════════════════════════════════════════════════════════════
#
# WHAT A READER SAW, 2026-09-28 13:20Z. The Tokyo and Beijing week — Alcaraz v
# Michelsen, Borges v Djokovic, Badosa v Kasatkina and ~40 more — each printed
# as TWO cards: Kalshi's row on the tour rail (`tennis_wta`, "Today 10:00 PM",
# 64/36) and Polymarket's in search (`tennis_other`, "Tomorrow 8:00 PM", 66/34).
# ESPN lists every one of them (Japan Open `5-2026`, China Open `959-2026`).
#
# WHY NOTHING REACHED THEM. `anchorable_sport_keys` scopes the anchor to the
# buckets that name a tournament, and we hold no `tennis_*_japan_open` or
# `tennis_*_china_open` bucket — so the whole tour outside the Odds API's list
# was never anchored, and the twin sweep refuses every pair as "neither
# tournament-keyed". Its docstring deferred the generic buckets to a twin
# cleanup that reads `espn_id` collisions, and these rows have no `espn_id`.
#
# WHAT THE TOURNAMENT SCOPE WAS PROTECTING, AND WHY IT STILL HOLDS. Anchored
# wide, a `tennis_atp` row contests its `tennis_atp_us_open` twin and the
# at-most-one rule anchors neither. That contest cannot happen here: this pass
# reads ONLY the competitions of tournaments no bucket names, so a tournament
# row never has a competition to contest. A competition a tournament-keyed row
# still claims is refused outright, the old way.
#
# AND THE CONTEST THAT REMAINS IS RESOLVED, NOT REFUSED. Two generic rows
# claiming one ESPN competition are one match written twice (measured over the
# ±7-day window on the specimen day: 214 competitions claimed, 91 by more than
# one row, 0 by a tournament row). Refusing leaves the reader two cards
# forever. So ONE row takes the id and the others take the reversible
# `provenance:duplicate-of:` label that every surface already folds — markets
# (`folded_event_ids`), chart and probability sources
# (`folded_probability_sources`). The id goes on one row only, so
# `merge-duplicate-events` (which deletes the loser of a pair SHARING a provider
# id) is never armed. Ruling 048's direction is kept: the kept row is the
# id-anchored one, and nothing is absorbed, deleted or re-pointed.

#: The generic buckets' read window. Narrower than the tournament pass's 21
#: days because the generic buckets are ~15x larger and the board only carries
#: the current week's tournaments; ±7 days covers a draw's first round to its
#: final with a day either side.
GENERIC_ANCHOR_WINDOW_DAYS = 7

#: Why a contested competition was left alone. Each is a sentence to act on.
CONTEST_TOURNAMENT_CLAIMANT = "tournament-bucket-claimant"
CONTEST_FOREIGN_ESPN_ID = "claimant-holds-another-espn-id"
CONTEST_SETTLED_GHOST = "non-canonical-claimant-carries-a-result"


def bucketless_competitions(
    sport_keys: Iterable[str], competitions: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The competitions of every board tournament NO bucket of ours names.

    The complement of :func:`anchorable_sport_keys`: a tournament is either
    anchored through its own bucket or through the generic buckets, never both,
    so the two passes cannot claim one competition from two sides.

    A DOUBLES draw is bucketless in every tournament (#12450). The tournament
    buckets come from the Odds API, which lists singles only, so both venues'
    doubles rows sit in the generic buckets in a US Open week too. If a
    tournament row ever does claim one, :func:`pick_contest_canonical` refuses
    the contest, as it does for singles.
    """
    competitions = list(competitions)
    named = set(named_board_tournaments(sport_keys, competitions).values())
    return [
        c for c in competitions
        if (token := _fold_token(c.get("event_name")))
        and (token not in named or c.get("draw") in DOUBLES_SLUGS)
    ]


def with_held_competitions(
    bucketless: list[dict[str, Any]],
    competitions: Iterable[dict[str, Any]],
    held_ids: Iterable[Any],
) -> list[dict[str, Any]]:
    """The generic pass's competitions: the bucketless ones, plus every board
    competition whose id a generic row ALREADY holds. Pure. #9465.

    :func:`bucketless_competitions` assumes a tournament stays bucketless for
    the week. It does not: the Odds API opened ``tennis_atp_china_open`` at
    18:07Z on 2026-09-28, the day after the tour-week pass had put ESPN's id for
    Borges v Djokovic (183455) on Kalshi's ``tennis_atp`` row. From then on the
    competition was no longer bucketless, so the holder fell out of the generic
    pass (no more ESPN writes), the new tournament row's stamp was refused
    because the id was held, and the reader got two cards with two numbers.

    Keeping a held competition in the generic set lets the holder keep its
    authority writes and puts the late tournament row into the same contest,
    where :func:`pick_contest_canonical`'s rule 1 keeps the holder.
    """
    out = list(bucketless)
    seen = {c.get("espn_competition_id") for c in out}
    held = {str(h) for h in held_ids if h is not None}
    for c in competitions:
        comp_id = c.get("espn_competition_id")
        if comp_id is not None and str(comp_id) in held and comp_id not in seen:
            out.append(c)
            seen.add(comp_id)
    return out


def generic_sport_keys(sport_keys: Iterable[str]) -> list[str]:
    """``tennis_atp``, ``tennis_wta``, ``tennis_other`` — the buckets naming no event."""
    return [
        k for k in sport_keys
        if isinstance(k, str) and k.startswith("tennis") and tournament_token(k) is None
    ]


def pick_contest_canonical(
    comp_id: str, claimants: list[dict[str, Any]]
) -> tuple[Optional[int], list[int], Optional[str]]:
    """One ESPN competition, several of our rows: which keeps the card? Pure.

    ``claimants`` carry ``event_id``, ``sport_key``, ``espn_id`` and
    ``has_result``, and optionally ``tournament_keyed`` for a row whose key the
    caller did not read (the tournament pass selects rows, not keys). Returns
    ``(canonical_id, ghost_ids, refusal)`` —
    ``refusal`` is set, and the other two empty, when the contest is not ours
    to decide.

    The order, and why each rule is there:

    1. A row that already holds THIS competition's id is the canonical. The
       choice is made once and every later pass re-reads it from the id, so the
       card never flips between rows from one beat to the next.
    2. A tour-keyed row (``tennis_atp``/``tennis_wta``) beats ``tennis_other``:
       the tour rail lists only its own key, so keeping the ``tennis_other``
       copy would take the match off the WTA page it is on today.
    3. The lowest id, the row minted first — stable, and it is not a guess
       about quality: the fold carries every ghost's markets and sources onto
       whichever row wins, so nothing a reader sees depends on this tiebreak.

    Refused, never guessed:

    * a tournament-keyed claimant — that pair belongs to the tournament pass
      and the twin sweep, which already have a rule for it — UNLESS exactly one
      claimant holds this competition's id and that holder is generic (#9465).
      That is a tournament bucket that opened after the tour-week pass had
      already chosen the holder. Rule 1 still decides it: the holder keeps the
      card and the late tournament row is labelled. Neither older rule can:
      the stamp is refused because the id is held, and the twin sweep refuses
      because the bare row now carries a provider id;
    * a claimant holding a DIFFERENT ESPN id — our rows disagree with ESPN
      about identity, and a label would bury the disagreement;
    * a non-canonical claimant carrying a final score — the twin sweep's
      finding that a ghost never carries one (0/172) is what makes the label
      safe; a scored ghost means the premise does not hold for this pair.
    """
    def _tournament(c: dict[str, Any]) -> bool:
        return bool(c.get("tournament_keyed") or tournament_token(c.get("sport_key")))

    held = [c for c in claimants if c.get("espn_id")]
    if any(_tournament(c) for c in claimants):
        late_bucket = (
            len(held) == 1
            and str(held[0]["espn_id"]) == str(comp_id)
            and not _tournament(held[0])
        )
        if not late_bucket:
            return None, [], CONTEST_TOURNAMENT_CLAIMANT
    if any(str(c["espn_id"]) != str(comp_id) for c in held):
        return None, [], CONTEST_FOREIGN_ESPN_ID
    ranked = sorted(
        claimants,
        key=lambda c: (
            not c.get("espn_id"),
            c.get("sport_key") == "tennis_other",
            c["event_id"],
        ),
    )
    canonical, ghosts = ranked[0], ranked[1:]
    if any(g.get("has_result") for g in ghosts):
        return None, [], CONTEST_SETTLED_GHOST
    return canonical["event_id"], [g["event_id"] for g in ghosts], None


def kept_page_shows(canonical: Any, other: Any) -> bool:
    """Would ``canonical``'s page still show ``other``'s chance once it is labelled? #12450.

    A chance is stored for the side its own row lists first. When the two rows
    list the sides in opposite order, or spell them too differently to tell, the
    kept page leaves the labelled row's chance out and that venue is on no page at
    all. Asked with the page's own rule, so the label and the page cannot disagree.
    """
    return read_orientation_agrees(
        canonical.home_team_name,
        canonical.away_team_name,
        other.home_team_name,
        other.away_team_name,
        canonical_home_id=getattr(canonical, "home_team_id", None),
        canonical_away_id=getattr(canonical, "away_team_id", None),
        other_home_id=getattr(other, "home_team_id", None),
        other_away_id=getattr(other, "away_team_id", None),
    )


def carried_start(
    canonical: dict[str, Any],
    ghosts: Iterable[dict[str, Any]],
    *,
    may_set: Any = provider_may_set_start,
) -> Optional[tuple[Any, str]]:
    """The ghost's start the canonical should wear, or ``None``. Pure.

    WHY. The tour-keyed row the contest keeps is almost always Kalshi's, and a
    Kalshi tennis start is a DATE — ``05:00:00Z`` on the day, 694 of 694 in the
    specimen window. Its Polymarket ghost carries the venue's real start
    (Alcaraz v Michelsen: ``2026-09-30T01:00Z``, 10am in Tokyo, against Kalshi's
    ``2026-09-29T05:00Z``), and ESPN's own date is its midnight-ET placeholder
    until the order of play is out, so the authority write cannot fix it.
    Keeping the row without the start would print one card at the wrong time.

    The judgement is the registry's, not this function's: a ghost's start is
    carried only when ``commence_time_write_authorized`` lets that ghost's
    source overwrite the canonical's — ``polymarket_venue`` over ``kalshi`` is
    ``polymarket_venue_corrects_a_kalshi_expiration`` — and never between two
    rows of the SAME source, where the registry's same-record-revision licence
    would let one listing's copy overrule another's. Ghosts that disagree
    among themselves carry nothing; that is a choice, and this declines it.
    """
    offers = {
        (g.get("commence_time"), g.get("commence_time_source"))
        for g in ghosts
        if g.get("commence_time") is not None
        and g.get("commence_time_source")
        and g.get("commence_time_source") != canonical.get("commence_time_source")
        and may_set(canonical.get("commence_time_source"), g["commence_time_source"])
    }
    if len(offers) != 1:
        return None
    (start, source), = offers
    if start == canonical.get("commence_time"):
        return None
    return start, source

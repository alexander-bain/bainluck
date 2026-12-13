"""Candidate selection for the Discover / Sports feed's game-event pool.

WHY THIS EXISTS (#2065)
-----------------------
``_score_events`` selected its candidates with ONE ``ORDER BY`` and ONE
``LIMIT 500`` spanning all three status tiers.  The ordering (live → recently
finished → scheduled, then ``commence_time DESC``) was added so that thousands
of scheduled events could not crowd out live ones.  It does the opposite at full
strength: **any single tier that overflows the cap starves the other two
entirely, and any single sport that overflows it starves every other sport.**

Measured on production ``a13239f1``, 2026-08-21, before a line of this was
written:

=========================================================  ==========
events matching the window predicate                           25,610
…carrying any ``win_probability_sources``                         170
rows admitted by the ``LIMIT 500`` cap                            500
…that are ``live``                                         500 (100%)
…that are ``esports``                                             488
…carrying any probability source                                    8
scheduled events admitted (73 with data exist)                      0
completed/closed admitted (72 with data exist)                      0
=========================================================  ==========

The 500 admitted rows spanned a *fifteen minute* ``commence_time`` band, and the
feed served one real game — rendered twice, as two cards.

TWO GUARDS, BECAUSE THE TWO FAULTS ARE INDEPENDENT
--------------------------------------------------
1. **Exact-duplicate collapse.**  2,911 live ``esports`` rows resolved to *ten*
   distinct matchups: mean 291 copies each, max 364, **zero singletons**.  Rows
   sharing ``(sport, home, away, commence_time)`` are byte-identical restatements
   of one fixture, so we keep the richest one.

   This is a DISPLAY-layer collapse of identical rows and nothing more.  It is
   **not** a matching fix and must not be described as one: near-miss aliases
   (#1986's ``"tampa bay"`` vs ``"tampa bay rays"``) are out of scope *by
   construction* and remain the registry's under ruling 048.

2. **Per-tier quotas.**  The collapse alone fixes today and not the class.  With
   zero duplicates a legitimate flood re-creates the starvation — 2,703
   *distinct* esports matchups were created in the seven days to 2026-08-21 — so
   each tier gets a floor that no sibling can take.

Measured effect of the collapse alone on that same pool: **25,610 → 279**
candidates (live 2,941→39, recent 19,900→144, scheduled 2,769→96).  The cap
stops binding, and every tier is admitted.

PROVING THIS
------------
The feed's integration harness mocks ``db.execute``, so no test in this repo
ever runs this SQL.  Two things close that gap and both are load-bearing:
``tests/test_feed_event_candidates.py`` compiles the statement against the real
PostgreSQL dialect and asserts its shape, and the queue's production evidence
runs the compiled SQL against the live database.  A window query that satisfies
SQLAlchemy but not Postgres would otherwise pass every gate.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import Select, String, and_, case, func, or_, select

from app.models import Event, Sport
from app.utils.event_completion import EVENT_SUSPENDED
from app.utils.proven_duplicates import not_a_proven_duplicate
from app.utils.sports_first_page_rails import (
    CLIENT_COMPLETED_MAX_AGE_HOURS,
    SCHEDULED_TIPOFF_GRACE,
)

# Status tiers.  These integers are PARTITION LABELS and quota keys, not a
# display order — the caller applies its own `ORDER BY` after this pass — which
# is why `TIER_SUSPENDED` can be appended at 3 without claiming that a suspended
# match is less interesting than a scheduled one.
TIER_LIVE = 0
TIER_RECENT = 1
TIER_SCHEDULED = 2
#: live/048 + CERT-786 — see :data:`TIER_QUOTAS` for why this is its own tier
#: rather than a fourth member of :data:`RECENT_STATUSES`.
TIER_SUSPENDED = 3

RECENT_STATUSES = ("completed", "closed")

#: Total rows the candidate pass may return.  Deliberately UNCHANGED from the
#: single ``LIMIT 500`` this replaces — the fix is how the budget is *divided*,
#: not how big it is, so no latency claim rides on it.  Still unchanged through
#: live/048: the suspended tier is funded by re-dividing, not by growing.
EVENT_CANDIDATE_BUDGET = 500

#: Per-tier hard caps.  They sum to :data:`EVENT_CANDIDATE_BUDGET`, and each one
#: sits above the deduplicated tier size measured on production 2026-08-21
#: (live 39, recent 144, scheduled 96) — so on a real slate nothing is cut and
#: the quotas are inert.  They bind only under a flood, which is the whole point.
#:
#: ── WHY `suspended` GOT ITS OWN FLOOR (live/048, CERT-786) ──
#:
#: The obvious move was to add it to :data:`RECENT_STATUSES`, and that would
#: have reintroduced #2065 in miniature.  A suspended row IS recent, but its
#: measured population is a flood with a flood's shape — ~500 rows/day, 89% of
#: them esports fixtures whose only source went dark — while the recent tier's
#: deduplicated size on a real slate is 144 against a quota of 150.  Six slots
#: of slack is not a floor.  A quiet night of esports outages would have taken
#: "Just Happened" away from real finished games, which is precisely the
#: starvation this module exists to prevent, arriving through the door the
#: module left open.
#:
#: So it gets a tier, and the module's own rule applies unchanged: *each tier
#: gets a floor that no sibling can take.*
#:
#: THE 50 IS FUNDED FROM `TIER_LIVE`, 200 → 150, and that is the safest of the
#: three places it could have come from.  Measured deduplicated tier sizes leave
#: live with 161 slots of headroom, recent with 6 and scheduled with 54, so live
#: is the only tier that can pay without moving its floor near its measurement —
#: 150 is still 3.8× the 39 rows live actually carries.  It is also the tier a
#: suspended row COMES FROM: a live match going into a rain delay moves between
#: exactly these two tiers, so the budget follows the row.
TIER_QUOTAS = {
    TIER_LIVE: 150,
    TIER_RECENT: 150,
    TIER_SCHEDULED: 150,
    TIER_SUSPENDED: 50,
}


def candidate_window_conditions(
    *,
    now,
    live_start_cutoff,
    upcoming_cutoff,
    recent_cutoff,
    marquee_upcoming_cutoff=None,
    marquee_sport_keys=(),
):
    """The status × time window the game-event candidate pass selects on.

    ONE DEFINITION, AND IT IS NEW (live/048, CERT-786).  This predicate used to
    live inline in ``_score_events`` with a hand-written copy of it in
    ``tests/test_feed_event_candidates.py`` — a copy whose docstring said "the
    exact predicate ``_score_events`` accumulates", which was true when it was
    written and is exactly the kind of claim that stops being true silently.
    When ``suspended`` was added to the vocabulary the route was one of the
    places that had to learn the word and did not; a test holding its own copy
    of the predicate could not have caught that, because the copy would have
    been just as wrong and just as green.  So the copy is gone: the route calls
    this, the executing test calls this, and there is nothing left to diverge.

    The windows are passed in rather than computed here because the caller
    widens them for ``my_teams_only`` (72h back / 7d forward instead of 24h /
    12h), and that choice belongs to the request, not to the predicate.

    Arms, in order:

    * ``live`` — no lower bound; a long game is still a game.  The upper bound
      is a small clock-drift buffer against rows stuck ``live`` with a future
      start (see :func:`app.utils.lifecycle.served_event_status`).
    * ``scheduled`` — ahead of us, inside the upcoming window.
    * ``scheduled`` again, out to ``marquee_upcoming_cutoff``, for the handful of
      sports in ``marquee_sport_keys`` — see below.
    * ``completed`` / ``closed`` — recently finished.
    * ``suspended`` — recently *not* finished, on the same window as the Final
      it replaced.  See the route-side comment for why it shares that window
      rather than the live arm's open floor.  A suspended row with NO SCORE is
      also cut off at the finished-card horizon; see below.

    ── WHY A SCORELESS SUSPENDED ROW STOPS AT THE FINISHED-CARD HORIZON (#10001) ──

    The route-side comment promised that a suspended card "ages out where that
    Final would have".  It did not.  The arm used ``recent_cutoff`` (24h), and
    the Final it stands in for leaves the page sooner: both clients delete a
    finished card :data:`CLIENT_COMPLETED_MAX_AGE_HOURS` (8h) after it ended,
    and neither client ever ages out a ``suspended`` card, so the server's 24h
    was the card's whole life.  Measured 2026-10-01 06:04Z: KBO NC Dinos @
    Doosan Bears 15321661 (first pitch 09:33Z the day before, no score, still
    ``suspended``) came in through the iPhone's events backfill and sat second
    in "Live & Paused", the top section of the Sports tab, above every one of
    the night's MLB playoff finals.

    The clock is the KNOWN START, ``commence_time``.  A suspended row has no
    honest finish: ``events`` stores no pause time, and a suspension is not an
    end.  The clients' own rule for a finished card with no ``ended_at`` falls
    back to ``commence_time`` too.  So the cutoff is 8h from first pitch, kept
    with ``>=`` because the client's strict ``>`` still paints a card at
    exactly the threshold.  It is the ordinary 8h, never the 14h marquee-final
    window: that one belongs to a card Discover kept as a final, which a
    suspended card cannot be, and it is not a bonus for the sport.

    IT BINDS ONLY THE ROW WITH NO SCORE.  A recorded score (either side, 0
    included) is the evidence that play happened and stopped, and that row is
    the one live/048 built this state for.  CERT-752's De Jong v Passaro, 1-2 in
    sets, suspended ~15h after its start with a resumption scheduled, is still a
    true "paused" card at 15h, and ``test_suspended_is_reachable_cert_786``
    holds it on the page.  A scoreless suspended row makes no such claim.  It is
    a stand-in for a game nobody recorded, like the esports rows whose only
    source went dark, and it gets no longer than the Final it stands in for.
    The scored arm keeps exactly the window it had, so a scored row that never
    resumes still ages out at ``recent_cutoff`` as before.

    This only ever TIGHTENS: both arms are also bounded by ``recent_cutoff``,
    so a caller's narrower window still wins.  A scoreless pause inside 8h of
    first pitch (a rain delay before the first pitch, an id-anchored row #5602
    lifts within the tier) is admitted as before.  A row that resumes goes back
    to ``live`` and gets the live arm's open floor.  ``completed``/``closed``
    aging is untouched, and so is the stored row: nothing here grades,
    relabels or clears it.  Why the row stays ``suspended`` is #5711's question.

    ── WHY THE SCHEDULED ARM IS TWO ARMS (#6690, live/346) ──

    The single 12-hour arm made the evening feed structurally incapable of
    showing tomorrow's games.  Twelve hours forward from 9 PM Pacific reaches
    9 AM Pacific, and no North-American game starts before that: measured on
    2026-09-16 at 04:15Z the nearest marquee kickoff was 12.3h out and Thursday
    night's NFL game 20.0h out, so ``/api/feed?mode=sports`` served 26 event
    cards of which **zero** were ``scheduled`` and the web "Upcoming" rail held
    nine UFC concepts and a golf tournament — no game at all.

    Widening the single arm to 36h is the move this deliberately does NOT make.
    The window is also the candidate budget's intake: 36h holds 306 scheduled
    rows against a quota of 150, and the overwhelming majority are ITF/challenger
    tennis that the ``min_score`` gate discards downstream anyway.  Widening for
    everyone spends the budget on rows the feed will never serve and starves the
    games it exists to carry.

    So the widening is scoped to the sports a reader opens the app for.  The
    caller passes its own Tier 1+2 allowlist rather than this module minting a
    second one — there is exactly one such list in the codebase and it stays
    that way.  Omit either argument and the predicate is the one-armed original,
    which is what ``my_teams_only`` (already 7 days forward for every sport)
    continues to use.
    """
    marquee_keys = tuple(marquee_sport_keys or ())
    scoreless_suspended_cutoff = now - timedelta(hours=CLIENT_COMPLETED_MAX_AGE_HOURS)
    scheduled_floor = now - SCHEDULED_TIPOFF_GRACE
    scheduled_arms = [
        and_(
            Event.status == "scheduled",
            Event.commence_time >= scheduled_floor,
            Event.commence_time <= upcoming_cutoff,
        )
    ]
    if marquee_upcoming_cutoff is not None and marquee_keys:
        scheduled_arms.append(
            and_(
                Event.status == "scheduled",
                Event.commence_time >= scheduled_floor,
                Event.commence_time <= marquee_upcoming_cutoff,
                Sport.key.in_(marquee_keys),
            )
        )

    return [
        or_(
            and_(
                Event.status == "live",
                Event.commence_time <= live_start_cutoff,
            ),
            or_(*scheduled_arms),
            and_(
                Event.status.in_(RECENT_STATUSES),
                Event.commence_time >= recent_cutoff,
            ),
            and_(
                Event.status == EVENT_SUSPENDED,
                Event.commence_time >= recent_cutoff,
                or_(
                    Event.home_score.isnot(None),
                    Event.away_score.isnot(None),
                    Event.commence_time >= scoreless_suspended_cutoff,
                ),
            ),
        )
    ]


def status_tier_expr():
    """SQL tier of an event row — live (0), recent (1), scheduled (2), suspended (3).

    The suspended arm sits ABOVE the ``else_`` deliberately.  Before live/048
    the ``else_`` meant "scheduled", and it was right, because the four states
    it dispatched over were exhaustive.  A fifth state made the ``else_`` a
    catch-all that silently filed an already-played match into the tier for
    matches that have not started — sorted by ``commence_time DESC`` within a
    tier whose other rows are all in the FUTURE, so the suspended rows landed at
    the bottom and were the first thing the quota cut.
    """
    return case(
        (Event.status == "live", TIER_LIVE),
        (Event.status.in_(RECENT_STATUSES), TIER_RECENT),
        (Event.status == EVENT_SUSPENDED, TIER_SUSPENDED),
        else_=TIER_SCHEDULED,
    )


def identity_incomplete_expr():
    """True when a row cannot be safely identified for duplicate collapse.

    ``PARTITION BY`` treats NULLs as EQUAL, so a row missing any part of its
    identity would be fused with every other such row in the same bucket.  Those
    rows partition on their own ``id`` instead and can therefore never be
    collapsed with anything.

    The live arm is the EMPTY STRING, not NULL: ``home_team_name``,
    ``away_team_name`` and ``commence_time`` are all NOT NULL in the schema, so
    the NULL arms are unreachable today and are kept for the column that loosens
    later.  Either way this is latent rather than live — production measured zero
    empty and zero NULL names across all 25,610 candidates on 2026-08-21 — which
    is exactly why it needs a test and not a comment.  Mutation M2 deleted this
    guard and the first version of that test still passed, because it varied the
    away name and so never made two rows share a key.
    """
    return or_(
        Event.home_team_name.is_(None),
        Event.away_team_name.is_(None),
        Event.commence_time.is_(None),
        Event.home_team_name == "",
        Event.away_team_name == "",
    )


def survivor_order():
    """Which copy of a duplicated fixture wins, most significant key first.

    ``has probability sources`` leads, because a copy that can render a
    probability is strictly more useful than one that renders a blank card — the
    MLB row on the 2026-08-21 feed served ``current_odds: null``.  Then ``has a
    score``.  Then the lowest ``id``: the original row that other tables link
    to, and the key that makes this choice deterministic rather than merely
    arbitrary.

    ``IS NOT NULL`` ALONE IS NOT THE PREDICATE, and the first draft of this used
    it.  SQLAlchemy's JSON type serialises Python ``None`` to the JSON text
    ``'null'`` rather than to SQL NULL, so an ORM-written source-less row reads
    as *having* sources and the blank copy wins the tiebreak.  Today's
    production rows are true SQL NULL (25,442 NULL / 167 real / **zero** empty
    ``{}`` across the 25,610 candidates), so this is latent there rather than
    live — but the executing test in ``test_feed_event_candidates.py`` caught it
    immediately, and a shape-only assertion never would have.  Compare the text
    form so all three spellings of "nothing" collapse to the same answer.

    Ranking finer than "has sources" — by the *number* of sources, say — was
    declined: counting JSONB keys needs a correlated subquery per row across the
    whole window, and no measurement showed a benefit worth that.

    ``has_opening`` WAS ADDED LATER (#2213), AND THE MEASUREMENT THAT WAS MISSING
    ABOVE NOW EXISTS.  On 2026-08-25 the Red Sox–Marlins duplicate pair reached
    the tiebreak with **both** rows carrying sources and **both** carrying a
    score, so the decision fell all the way through to ``Event.id.asc()`` — and
    the lowest id was the wrong row.  Ids are creation order, and the
    schedule-only pipeline creates six days early:

    ======================  =========================  =========================
    row                     ``15228865`` (StatPal)     ``15291666`` (ESPN/odds)
    ======================  =========================  =========================
    created                 2026-08-19 (wins on id)    2026-08-25
    sources                 ``mlb`` alone              espn + betting + stat_model
    opening probabilities   none                       0.4209 / 0.5791
    the card it renders     50%/50%, one signal bar    57%/43%, "Opened 58%/42%"
    ======================  =========================  =========================

    So "collapse to one card" would have kept the *worse* card — a coin-flip
    reading off a single source, replacing a real blend — and the duplicate bug
    would have been traded for a quality bug that is harder to see.  **Arriving
    first is not evidence of being better; for this pair it is evidence of the
    opposite**, because the pipeline that creates earliest is the one carrying
    least.

    ``opening_home_probability IS NOT NULL`` is a plain column test — no
    subquery, no JSONB traversal — and it separates "a betting source has priced
    this row" from "this row is a schedule entry".  It is deliberately a proxy
    for richness rather than a measure of it; true source-count ranking stays
    declined on the cost grounds above, which still hold for the 25,610-row
    Discover pool.

    WHERE IT SITS, AND WHY IT MOVED (CERT-407)
    ------------------------------------------
    The first version of this placed ``has_opening`` directly below
    ``has_sources`` and therefore ABOVE ``has_score``.  CERT-407 blocked on that
    ordering and the finding was right: it makes a row that has merely been
    PRICED outrank a row that has actually been PLAYED.  Driven on a real pair,
    it kept an opening-priced scoreless row and suppressed the only row carrying
    ``2–1`` — trading #2213's duplicate bug for a fresher one in which My Stuff
    shows a live card that does not know the score.

    The two keys answer different questions and the order between them is the
    whole content of the repair:

    ``has_score``    is direct evidence about the FIXTURE — this row knows what
                     is happening in the game.
    ``has_opening``  is evidence about the PIPELINE that wrote the row — some
                     betting source has priced it at least once.

    Direct evidence about the game wins, so ``has_score`` leads.  The #2213 pair
    is untouched by the swap because BOTH of its rows carry a score: the tie
    ``has_opening`` was added to break is still the tie it breaks, one key later.
    That non-obvious fact is why the repair keeps two separate tests — one for
    the key's POSITION, one for its PRESENCE — since a corpus that proves either
    alone will happily pass with the other broken.

    The key remains inert for every pre-existing test in
    ``test_feed_event_candidates.py`` (their fixtures set no opening odds), which
    is the check that it widens the order rather than reordering it.
    """
    sources_text = func.cast(Event.win_probability_sources, String)
    has_sources = case(
        (
            and_(
                Event.win_probability_sources.isnot(None),
                sources_text.notin_(("null", "{}")),
            ),
            1,
        ),
        else_=0,
    )
    has_opening = case(
        (Event.opening_home_probability.isnot(None), 1),
        else_=0,
    )
    has_score = case(
        (or_(Event.home_score.isnot(None), Event.away_score.isnot(None)), 1),
        else_=0,
    )
    return [
        has_sources.desc(),
        has_score.desc(),
        has_opening.desc(),
        Event.id.asc(),
    ]


def scheduled_rank_columns(marquee_sport_keys=()):
    """The two sort keys that decide which *scheduled* rows survive the quota.

    ── WHY `commence_time DESC` WAS THE WRONG KEY (#6690, live/346) ──

    The ranked pass row-numbers every tier with one ``ORDER BY commence_time
    DESC``.  For ``live``, ``recent`` and ``suspended`` that is right: their rows
    are in the past, so DESC is "most recent first" and the quota cuts the
    stalest.  For ``scheduled`` every row is in the FUTURE, so DESC is
    "furthest away first" — rank 1 is the game nobody is thinking about yet and
    the rows the quota discards are the ones kicking off next.

    It was inert when written (96 scheduled rows against a quota of 150,
    measured 2026-08-21) and is inert no longer: on 2026-09-16 the scheduled
    tier held 170 rows, so the 20 most imminent games were being cut nightly by
    a key that was never meant to choose between real games at all.  That is the
    "eligible major games disappear" symptom in launch block 5, and it is why
    the window widening above could not ship on its own — a 36h window under a
    DESC key would have cut *everything inside eleven hours*.

    Two keys, most significant first:

    1. ``marquee_rank`` — 0 for a scheduled row in a Tier 1+2 sport, 1 for
       everything else.  A slate of obscure overnight fixtures can no longer
       push tomorrow's NFL game out of the pool, whatever the pool size.
    2. ``scheduled_time`` — ``commence_time`` ASC, so within each of those two
       groups the quota cuts the furthest away and never the imminent.

    Both are NULL/constant outside the scheduled tier, and ``row_number`` only
    compares rows inside one partition, so the live, recent and suspended tiers
    fall straight through to the unchanged ``commence_time DESC``.  That is the
    inertness claim, and it is structural rather than measured: those tiers
    cannot see these columns vary.
    """
    marquee_keys = tuple(marquee_sport_keys or ())
    is_scheduled = status_tier_expr() == TIER_SCHEDULED
    marquee_rank = (
        case((and_(is_scheduled, Sport.key.in_(marquee_keys)), 0), else_=1)
        if marquee_keys
        else case((is_scheduled, 1), else_=1)
    )
    scheduled_time = case((is_scheduled, Event.commence_time), else_=None)
    return marquee_rank.label("marquee_rank"), scheduled_time.label("scheduled_time")


def suspended_anchor_rank():
    """0 for a SUSPENDED row a provider knows by id, 1 for everything else. #5602.

    ── WHY `commence_time DESC` ALONE CUT THE GRADED FIGHT ──

    The suspended tier is a flood with a flood's shape (see :data:`TIER_QUOTAS`),
    and nearly all of it is id-less. Production 2026-09-30 07:5xZ: 467 suspended
    rows in the 24h window, and 16 of them carry an `espn_id` or an
    `external_id`. The other 451 (310 tennis, 62 esports, 57 soccer) are claims
    whose only source went dark. Under a quota of 50 ranked newest-first, an
    id-less claim three hours newer than its anchored twin was admitted and the
    twin was cut. Escuza v Borando: the Kalshi claim `15319837` (02:40Z, 46 rows
    ahead of it) made the pool and the Odds API row `15320966` (23:40Z, 94 ahead)
    did not. So the twin fold (`_merge_combat_claim_bouts`, #7993), which would
    have kept the anchored row and its "Ian Escuza wins", never saw the pair, and
    `/sports` printed "No result reported". With `?sport=mma` the pool is small,
    both rows are admitted, and the same feed serves the graded card. That is the
    control that puts the fault here and not in the fold.

    THE KEY IS THE FOLD'S OWN ANCHOR TEST, `espn_id` OR `external_id`
    (`event_twin_fold._group_is_id_anchored`), so the pool admits the row the fold
    would elect. It is not a richness guess: ruling 048 makes the id-anchored row
    the one the event page, the chart and the settlement path can reach, and a
    claim with no id could only ever have been created.

    It leads the suspended tier's ordering, ahead of `commence_time DESC`, which
    still orders each half. On today's population the 16 anchored rows take 16 of
    the 50 slots and the flood keeps the other 34, newest first. The key is the
    constant 1 outside the suspended tier and `row_number` only compares rows
    inside one partition, so the live, recent and scheduled tiers cannot see it
    vary. That inertness is structural, like :func:`scheduled_rank_columns`.
    """
    is_suspended = status_tier_expr() == TIER_SUSPENDED
    anchored = or_(Event.espn_id.isnot(None), Event.external_id.isnot(None))
    return case((and_(is_suspended, anchored), 0), else_=1).label(
        "suspended_anchor_rank"
    )


def _collapsed_subquery(where_clauses, name: str, marquee_sport_keys=()):
    """The duplicate-collapse pass, shared by both callers.

    Factored out for :func:`deduplicated_event_ids` (My Stuff) so the two
    surfaces cannot drift into two different definitions of "the same fixture".
    A second, subtly different partition key is a second set of duplicates.

    #2263: the proven-duplicate predicate is applied HERE, in the shared pass,
    for that same reason — and it is a DIFFERENT guard from the collapse below
    rather than a widening of it.  The collapse fuses rows that are identical on
    ``(sport, home, away, commence_time)``; the twins #2263 found differ by ONE
    MINUTE and by ``"St.Louis"`` vs ``"St. Louis"``, so the partition never
    groups them and both surfaces printed both rows.  Near-miss aliases stay out
    of scope for the collapse exactly as this module's header says — the
    difference is that a proven duplicate is not a near-miss guess.  It was
    established at the write side, by ESPN's own fixture resolving onto two of
    our rows, and this reads that finding rather than re-deriving it.

    It is deliberately not in the two callers.  #2213 exists because My Stuff
    took the other branch of an ``if`` and missed a guard Discover had; putting
    this in ``event_candidate_ids`` alone would rebuild that asymmetry, and
    #2213 does not already cover it — its twins were identical on the partition
    key, and #2263's are not.  In the shared pass a third caller cannot miss it.
    """
    dedup_partition = [
        Event.sport_id,
        Event.home_team_name,
        Event.away_team_name,
        Event.commence_time,
        case((identity_incomplete_expr(), Event.id), else_=None),
    ]

    where_clauses = [*where_clauses, not_a_proven_duplicate()]
    marquee_rank, scheduled_time = scheduled_rank_columns(marquee_sport_keys)

    return (
        select(
            Event.id.label("id"),
            status_tier_expr().label("tier"),
            Event.commence_time.label("commence_time"),
            marquee_rank,
            scheduled_time,
            suspended_anchor_rank(),
            func.row_number()
            .over(partition_by=dedup_partition, order_by=survivor_order())
            .label("dup_rn"),
        )
        .select_from(Event)
        .join(Sport, Event.sport_id == Sport.id)
        .where(and_(*where_clauses))
        .subquery(name)
    )


def deduplicated_event_ids(where_clauses) -> Select:
    """A SELECT of event ids with duplicates collapsed and NO tier quotas.

    WHY THIS EXISTS SEPARATELY (#2213)
    ----------------------------------
    ``event_candidate_ids`` does two things — collapse duplicates, then divide a
    500-row budget across three status tiers — and only the Discover/Sports pool
    ever called it.  **My Stuff took the other branch of the same ``if`` and got
    neither guard**, so the collapse that has protected Discover since #2065 was
    never applied to the surface Alex actually opens.

    The bill arrived on 2026-08-25: My Stuff rendered "Live Now (2)" for ONE
    game, Boston Red Sox @ Miami Marlins, as two cards disagreeing about it —
    57%/43% on the ESPN/odds row and 50%/50% on the StatPal row.  Both rows carry
    identical ``sport_id``, ``home_team_name``, ``away_team_name`` and
    ``commence_time``, so the existing partition key would have collapsed them
    unchanged.  Nothing new had to be invented; the guard simply was not wired to
    this branch.

    The quotas are deliberately NOT carried over.  They exist to stop one status
    tier starving another out of a shared 500-row budget, and My Stuff's pool is
    a different shape: it is already bounded to one user's teams, capped at 200,
    and restricted to tier-1/2 sports.  Imposing a 200/150/150 split on a pool
    that rarely exceeds 40 rows would add a cut that never binds — and if it ever
    did bind, it would silently drop one of Alex's own games, which is worse than
    the flood it would be guarding against.

    Ruling 048 is untouched, and the distinction matters enough to restate: this
    collapses two rows into one **CARD**, not into one **ROW**.  It mutates
    nothing, is reversible by deleting the ``where``, and both rows remain fully
    addressable at ``/api/events/{id}``.  Absorbing them into a single event row
    would need an id-anchored correspondence, which measurement says does not
    exist — 0 of 41 duplicate MLB pairs share any provider id (#2213).  That
    merge stays the registry's, behind the anchor channel.

    #2263 widened this: My Stuff also drops rows the registry has *proven* to
    duplicate another, which the partition key above cannot catch because those
    twins differ by a minute and a punctuation mark.  It arrives through the
    shared collapse pass, so this surface can never again be the one that missed
    a guard Discover had.
    """
    collapsed = _collapsed_subquery(where_clauses, "my_stuff_candidates_collapsed")
    return select(collapsed.c.id).where(collapsed.c.dup_rn == 1)


def sports_tab_event_ids(where_clauses) -> Select:
    """SELECT of Sports tab event ids: duplicates + proven twins collapsed, NO tier quotas (#15300).

    Call 266: rank may order the Sports tab; it may never decide what is on it.
    Unlike Discover's fixed 500-row pool divided by per-tier quotas, every
    game inside the active window belongs on the Sports tab regardless of how
    many live, scheduled, or recently finished games share that tier.
    """
    collapsed = _collapsed_subquery(where_clauses, "sports_tab_candidates_collapsed")
    return select(collapsed.c.id).where(collapsed.c.dup_rn == 1)


def event_candidate_ids(where_clauses, marquee_sport_keys=()) -> Select:
    """A SELECT of event ids: duplicates collapsed, then quota'd per tier.

    Returns a ``Select`` of ids for use as a subquery, so the caller keeps its
    single round trip and its existing ORM loader options.

    ``where_clauses`` must already carry the full candidate predicate — time
    window, sport filter, tag containment.  They are applied *inside* the window
    pass on purpose: quotas computed over an unfiltered pool would hand a
    filtered request the wrong slice.

    #2263: proven duplicates are dropped as well, by the shared collapse pass —
    see :func:`_collapsed_subquery` for why it lives there and not here.

    #6690: ``marquee_sport_keys`` reaches the *ordering* only.  It never widens
    or narrows the pool — that is the window predicate's job — so passing it
    cannot admit a row the caller's ``where_clauses`` did not already admit.
    """
    collapsed = _collapsed_subquery(
        where_clauses, "feed_event_candidates_collapsed", marquee_sport_keys
    )

    ranked = (
        select(
            collapsed.c.id.label("id"),
            collapsed.c.tier.label("tier"),
            func.row_number()
            .over(
                partition_by=collapsed.c.tier,
                # #6690 — the first two keys are inert outside the scheduled
                # tier by construction (see `scheduled_rank_columns`), so the
                # live/recent/suspended tiers rank on `commence_time DESC`
                # exactly as they did before. #5602's key is inert outside
                # the suspended tier the same way (`suspended_anchor_rank`).
                order_by=[
                    collapsed.c.suspended_anchor_rank.asc(),
                    collapsed.c.marquee_rank.asc(),
                    collapsed.c.scheduled_time.asc().nulls_last(),
                    collapsed.c.commence_time.desc(),
                ],
            )
            .label("tier_rn"),
        )
        .where(collapsed.c.dup_rn == 1)
        .subquery("feed_event_candidates_ranked")
    )

    quota_expr = case(
        (ranked.c.tier == TIER_LIVE, TIER_QUOTAS[TIER_LIVE]),
        (ranked.c.tier == TIER_RECENT, TIER_QUOTAS[TIER_RECENT]),
        # live/048 — named, not left to the `else_`. The `else_` is the
        # scheduled quota, and a new tier inheriting another tier's number is
        # how a floor gets shared by accident.
        (ranked.c.tier == TIER_SUSPENDED, TIER_QUOTAS[TIER_SUSPENDED]),
        else_=TIER_QUOTAS[TIER_SCHEDULED],
    )

    return select(ranked.c.id).where(ranked.c.tier_rn <= quota_expr)

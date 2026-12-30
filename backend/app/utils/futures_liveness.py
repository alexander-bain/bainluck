"""#2222 — ONE definition of "this futures market can still be priced".

WHY THIS FILE EXISTS
--------------------
``futures_price_refresh`` selects the markets to re-price and
``/api/admin/source-health/futures-price-freshness`` asserts that the same set
came back fresh. The module docstring of the task states the contract plainly:
*fix and guard cannot disagree about what they cover*. Until this file they
agreed only because the same six-line ``WHERE`` clause had been copied into six
places by hand — four in the route, two in the task, plus a third copy inside
the task's own ``remaining_stale`` census. Six copies of a predicate is not one
predicate; it is a drift waiting for the next clause.

#2222 is what the next clause looked like. Nineteen tier-1 markets — the
Champions League, Premier League and La Liga winner fields, Eurovision, the NBA
Coach of the Year, eight elections — sat permanently at the head of the refresh
queue, were attempted on every run, wrote zero, and held
``futures-price-freshness`` at ``red`` for a month. Every one of the nineteen
was **settled**. Not one of the liveness bounds could see it:

* ``status = 'open'`` — gotcha #33. A settled Kalshi market keeps
  ``status='open'`` in our database. It has never been a liveness test.
* ``resolution_date > NOW()`` — the task's docstring calls this "what actually
  keeps the dead out of the queue". Measured 2026-08-30, it does not: all
  nineteen carry a future ``resolution_date``, most of them one or two years
  past the date their own ticker encodes (``KXCOLOMBIAPRESR1-26MAY31`` →
  ``2027-05-31``; ``KXUCL-26``, a final played on 2026-05-30 → ``2028-05-29``).

TWO SIGNALS THAT DO KNOW, AND WERE BOTH BEING IGNORED
------------------------------------------------------
**1. Our own winner flag.** Sixteen of the nineteen already carry an outcome
with ``is_winner IS TRUE``. We had graded the contest and kept queueing it for a
price refresh. This is not new information arriving from anywhere — the writer
one level down already refuses to touch a settled outcome
(``_write_prices``), so the selector was queueing markets whose every
interesting outcome the writer was going to decline. The bound below is that
same refusal, moved to the place that can act on it.

``IS TRUE``, never ``= FALSE`` and never ``IS NOT NULL``: ``is_winner`` is
nullable with ``default=False``, so ``FALSE`` is ambiguous between "lost" and
"nobody has looked". ``TRUE`` is the only unambiguous arm and it is the only one
read here.

**2. The venue's own answer.** The remaining three have no winner recorded, and
for those the source says so directly:

* Kalshi returns the event with **no markets at all** — HTTP 200, book gone.
  That is the purge shape (gotcha #35: Kalshi EVENT data is permanent, MARKET
  data purges). Measured on all eighteen Kalshi rows: 200 with zero markets,
  unanimous, against a control (``KXSB-27``, live, 73M volume) that returns 32.
* Polymarket returns the Gamma event with ``closed: true`` on the event and on
  every one of its markets.

That answer is an *observation*, so it has to be recorded before it can be a
bound. The task stamps :data:`VENUE_SETTLED_KEY` on the market row the first
time a source says the market is over, and clears it the moment a price is
written again.

THE STAMP IS ON A CONFIRMATION DELAY, AND THAT IS THE SAFETY PROPERTY
----------------------------------------------------------------------
A single read must never retire a market. If Kalshi has a bad fifteen minutes
and answers "no markets" for a live event, an immediate exclusion would drop
that market out of BOTH the refresh set and the guard's denominator — it would
stop being priced and nothing would go red. That is the quiet direction, and it
is the one worth engineering against.

So the stamp does not exclude anything for :data:`VENUE_SETTLED_CONFIRM_HOURS`.
During that window the market stays fully eligible and keeps being retried; one
successful price clears the stamp and the clock. Only an absence that persists
across two days of hourly runs retires the row. The stamp is written **once**
(``WHERE ... IS NULL`` on the update), so the clock starts at first sighting and
a later run cannot keep pushing it forward.

THE COMPARISON IS TEXT, ON PURPOSE
-----------------------------------
The stamp is an ISO-8601 UTC string compared lexicographically against a
``to_char``-formatted cutoff, not a ``::timestamptz`` cast. ISO-8601 sorts in
time order, so the comparison is exact — and a cast cannot raise on a value some
other writer put there. The failure direction matters: a value that does not
parse as a date compares as text and, being alphabetically above a string
beginning with a year digit, leaves the row **eligible**. A corrupt stamp
therefore keeps a market live and noisy rather than silently retiring it.

WHAT THIS PREDICATE IS NOT
---------------------------
It is not a *settlement* authority and it writes nothing. It never sets
``status``, never grades an outcome, never deletes. It answers exactly one
question — *is it worth asking a venue for this market's price right now* — and
every caller that asks that question must ask it here.

Every measurement quoted above, the venue probes with their control, the
blast-radius table, and what was deliberately parked: ``docs/futures-price-dark-2222.md``.
"""

from __future__ import annotations

#: Hours a venue must keep saying "this market is over" before the market leaves
#: the refresh set. See the module docstring: the delay is the whole safety
#: property, and shortening it to zero is how a fifteen-minute upstream blip
#: retires a live market with nothing going red.
VENUE_SETTLED_CONFIRM_HOURS = 48

#: Top-level ``futures_markets.market_metadata`` key holding the first time a
#: source positively reported this market as over, as ``YYYY-MM-DDTHH:MM:SS``
#: UTC. Top level rather than nested: ``polymarket_event_id`` already
#: establishes that convention on this table, and a flat key is greppable and
#: needs no ``jsonb_set`` path handling.
VENUE_SETTLED_KEY = "price_refresh_venue_settled_since"

#: Ruling 198-B (Alex, Nov 15 2026): a market whose CURRENT book we refuse as too
#: wide keeps its number on its own page, with its "As of", and is never featured
#: on Discover. Nothing is blanked. The price refresh stamps ``…_first_at`` on a
#: read where the venue quoted books but no leg was accepted, and ``…_since``
#: (CONFIRMED) on the next such read from a later run: two refused reads in a row,
#: so one thin overnight read cannot take a market off Discover. Any accepted
#: price, from the refresh or the hourly poll, clears both. Discover's candidate
#: pool skips a market holding ``BOOK_REFUSED_KEY``. Same ``YYYY-MM-DDTHH:MM:SS``
#: UTC shape as ``VENUE_SETTLED_KEY``.
BOOK_REFUSED_FIRST_KEY = "price_refresh_book_refused_first_at"
BOOK_REFUSED_KEY = "price_refresh_book_refused_since"

assert isinstance(VENUE_SETTLED_CONFIRM_HOURS, int)  # interpolated into SQL

#: Keys `preserve_venue_settled` carries across an ingest poll's wholesale
#: ``market_metadata`` replace — the ones a poll neither knows nor may erase.
#: ``hook_staleness`` imports only the standard library, so this keeps the
#: module's zero-model-imports property.
from app.utils.hook_staleness import (  # noqa: E402
    HOOK_POLICY_METADATA_KEY,
    HOOK_PROB_METADATA_KEY,
)

#: #8265. The semantics v2 contract ``backfill_market_shapes`` merges in with
#: ``||`` and ``futures_unsupported_price.market_is_proved_exclusive_field``
#: reads. The poll does not classify, so the REPLACE erased it on every board
#: the poll touched, and every proved-field withholding arm then failed closed
#: until the backfill's id cursor came round again. Production 2026-10-03
#: 21:05Z, open tier<=2 Kalshi boards: all 52 polled in the last 150 minutes
#: had no ``shape``, and every one of the 6,769 not polled had one. That is how
#: ``/futures/61308736`` served "Jakub Mensik leads at 47%" with
#: ``prices_withheld: 0`` while all 25 legs carried a fresh zero volume.
MARKET_SHAPE_METADATA_KEY = "shape"

#: #10090. Where a Polymarket parent/field market records the YES token for each
#: of its outcomes, ``{"<outcome_id>": "<yes_token>"}``. Defined here, not in
#: ``polymarket_token_topup`` (which imports it), so this module keeps its
#: zero-model-imports property. ``topup_outcome_clob_tokens`` writes it with a
#: nested ``||`` merge; the hourly Polymarket poll does not know it, so its
#: REPLACE erased it on every parent it touched. Production 2026-10-30: six
#: live games carrying the key at 21:20Z had none after the 21:54Z poll, and
#: their headline legs fell off the live connection until a top-up came round.
#: The poll never writes this key, so carrying it back cannot override a fresh
#: value; Gamma's market-level ``clob_token_ids`` is a different key and still
#: arrives fresh from the poll.
OUTCOME_TOKEN_METADATA_KEY = "clob_yes_token_by_outcome"

#: #13903. Where the offline link backfill records which registry entities a
#: market's title and options name: ``{"batch", "title": [ids], "options": [ids]}``.
#: Defined here, not in ``services/entity_link_backfill`` (which imports it), so
#: this module keeps its zero-model-imports property. The polls build a market's
#: metadata fresh and never write this key, so carrying it back cannot override a
#: fresh venue value; without it the next Kalshi or Polymarket parent refresh
#: would erase the ties AND the batch tag that undo finds them by.
ENTITY_LINKS_METADATA_KEY = "cu_entity_links"

CARRIED_METADATA_KEYS = (
    VENUE_SETTLED_KEY,
    # 198-B: the poll REPLACES the blob hourly; without these it would erase the
    # refusal stamp every hour and a market would flicker back onto Discover.
    # The poll clears them itself, explicitly, when it accepts a price.
    BOOK_REFUSED_FIRST_KEY,
    BOOK_REFUSED_KEY,
    HOOK_POLICY_METADATA_KEY,  # #5531
    HOOK_PROB_METADATA_KEY,  # #5531
    MARKET_SHAPE_METADATA_KEY,  # #8265
    OUTCOME_TOKEN_METADATA_KEY,  # #10090
    ENTITY_LINKS_METADATA_KEY,  # #13903
)


def venue_answered(result) -> bool:
    """Has Kalshi declared this contract's outcome?

    ``result`` is ``'yes'`` / ``'no'`` once the venue settles and the EMPTY
    STRING while the contract trades — not ``None``. So the test is truthiness
    after a strip, never ``is not None``: `result is not None` is true of every
    active market Kalshi sends and would retire the whole book.

    Read off whichever shape the caller holds (raw dict value or the parsed
    ``KalshiMarket.result``); both carry the venue's own word verbatim.

    🔴 IT LIVES HERE BECAUSE THREE WRITERS NOW ASK IT (#5771, then #5896 twice).
    ``futures_price_refresh`` asks it to refuse a settlement as a price;
    ``kalshi._refresh_linked_game_books`` — the hourly pass that actually owns
    the linked game rows, and the one that was writing the artifact back every
    :20 while #5771's gate held — asks the same question of the same payload.
    A second copy would be a second opinion, which is the drift this module's
    docstring exists to refuse.

    The THIRD is ``_poll_live_prediction_market_prices``, and it is the one
    that decides whether any of this reaches a reader. Both writers above run
    HOURLY; that beat runs every two minutes, so it outnumbers them ~30:1 and
    its opinion is the one on the row almost all of the time. Measured on
    production 2026-09-16: the :20 pass withdrew market 61143994's two settled
    legs at 05:24:43Z and the two-minute beat wrote 0.99 back at 05:25:44Z.
    **The fix lived 61 seconds.** A refusal that only the slow writers make is
    not a refusal.

    Deliberately keyed on ``result`` and NOT on a status allowlist. The venue's
    status vocabulary is open: the 36 pre-kick-off candidates read on
    2026-09-13 12:32Z came back ``finalized`` (23), ``determined`` (3),
    ``active`` (8) and ``inactive`` (1 leg), and a rule written against the
    statuses known on the day would have missed every ``determined`` one.
    ``result`` is the venue's answer itself, and an unlisted status cannot
    hide it.
    """
    return bool(str(result or "").strip())


def event_pre_kickoff(event, *, now) -> bool:
    """Does OUR OWN row say this contest has not started?

    The Python twin of the clause the two hourly writers carry in SQL —
    ``e.status = 'scheduled' AND e.commence_time > NOW()`` — computed once in
    ``kalshi._LINKED_GAME_BOOKS_SQL`` and re-checked inside
    ``_KALSHI_WITHDRAW_PRE_KICKOFF_SQL``'s own ``WHERE``.

    🔴 IT EXISTS BECAUSE THE THIRD WRITER CANNOT ASK IN SQL.
    ``_poll_live_prediction_market_prices`` — the two-minute beat — updates
    through ORM attribute assignment, so reusing those statements would mix a
    Core ``update()`` into its flush ordering (gotcha #5). That is the same
    reason ``_clear_withdrawn_outcome`` restates #4356's three conditions as
    Python tests rather than importing the SQL, and this function is here
    rather than inline so the restatement is ONE object the guard tests can
    pin, not a copy per call site.

    ``now`` is keyword-only and has no default on purpose. Every caller already
    holds its beat's single clock, and a ``datetime.now()`` reached for in here
    would be a second opinion about when kick-off is — the shape gotcha #44 is
    about. A naive ``now`` raises on the comparison rather than guessing, which
    is the honest failure: ``commence_time`` is ``timestamptz``.

    Returns ``False`` for a missing event and for a missing ``commence_time``.
    Both mean "we cannot say this contest is still ahead of us", and the only
    action gated on this function is a WITHDRAWAL — so the unknown case must
    decline to act, never act on a guess.
    """
    if event is None:
        return False
    if event.status != "scheduled":
        return False
    commence_time = event.commence_time
    if commence_time is None:
        return False
    return commence_time > now


#: The BOOK half of #6522's stranded-hero test: is there no Kalshi leg on this
#: event still carrying a price? Written as a fragment against the caller's
#: ``events`` alias ``e``, the same way :data:`_VENUE_SETTLED_CUTOFF_SQL` is
#: written against ``fm``.
#:
#: 🔴 IT IS A CONSTANT BECAUSE THE SECOND CALLER ARRIVED (#6535), AND A COPY IS
#: THE FAILURE MODE THIS MODULE EXISTS TO REFUSE.
#: ``_KALSHI_STRANDED_PRE_KICKOFF_HERO_SQL`` asks it to take the withdrawn grade
#: off ``Event.win_probability_sources``; ``get_event_odds_history`` asks the
#: identical question to stop the CHART drawing the same grade one table over.
#: #6535's own scope note names that hazard by name — "a third opinion about the
#: same key in ``win_prob_snapshots`` is the same hazard" — so the two share one
#: object rather than one sentence each.
#:
#: 🔴 THE CHEAP SUBSTITUTE IS NOT EQUIVALENT, MEASURED RATHER THAN ASSUMED.
#: ``NOT jsonb_exists(e.win_probability_sources, 'kalshi')`` needs no join and is
#: true of exactly the rows the hero withdrawal has already drained, which makes
#: it look like a free way to ask this. On production 2026-09-16 16:xxZ, over the
#: 345 pre-kick-off events carrying a Kalshi chart series: the two agree on 4,
#: and the cheap form fires on **13 more whose Kalshi book is live** — it would
#: hide a legitimate curve on thirteen pages to repair four. An absent blend key
#: means the blend is not speaking; it does not mean the venue has gone quiet.
#:
#: ``current_probability IS NOT NULL`` and nothing else, because that is the
#: column every clearer in the #4356 / #5896 family writes ``None`` into — the
#: question is "did a withdrawal happen", not "is the price any good".
KALSHI_BOOK_SILENT_SQL = """
           NOT EXISTS (
                 SELECT 1
                   FROM futures_markets fm2
                   JOIN futures_outcomes fo2 ON fo2.market_id = fm2.id
                  WHERE fm2.event_id = e.id
                    AND fm2.source = 'kalshi'
                    AND fo2.current_probability IS NOT NULL
               )
"""

#: The same question as a standalone read for one event, for callers holding a
#: session rather than composing a sweep. Returns exactly one row: a row that
#: does not exist cannot be pre-kick-off either, and the only action gated on
#: this is a WITHDRAWAL — so ``None`` must read as "decline to act", which is
#: what a falsy scalar does.
KALSHI_BOOK_SILENT_FOR_EVENT_SQL = f"""
    SELECT{KALSHI_BOOK_SILENT_SQL.rstrip()} AS silent
      FROM events e
     WHERE e.id = :event_id
"""


#: SQL that formats "now, minus the confirmation window" in the same shape the
#: stamp is written in, so the two can be compared as text.
_VENUE_SETTLED_CUTOFF_SQL = (
    "to_char((NOW() AT TIME ZONE 'UTC')"
    f" - make_interval(hours => {VENUE_SETTLED_CONFIRM_HOURS}),"
    " 'YYYY-MM-DD\"T\"HH24:MI:SS')"
)

#: SQL that stamps the current UTC instant in the comparable shape.
VENUE_SETTLED_NOW_SQL = (
    "to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS')"
)

#: 198-B: an accepted price retracts both refusal stamps. Plain SQL text so the
#: refresh and the hourly poll run the identical statement (and this module keeps
#: its zero-model-imports property). Guarded so a market that never carried a
#: stamp is not rewritten.
CLEAR_BOOK_REFUSED_SQL = f"""
    UPDATE futures_markets
       SET market_metadata = market_metadata - '{BOOK_REFUSED_FIRST_KEY}' - '{BOOK_REFUSED_KEY}'
     WHERE id = :mid
       AND (market_metadata->>'{BOOK_REFUSED_FIRST_KEY}' IS NOT NULL
            OR market_metadata->>'{BOOK_REFUSED_KEY}' IS NOT NULL)
"""

#: 198-B: one refused read. The first stamps ``…_first_at``; a later run's
#: refused read, with no accepted price between (which would have cleared the
#: first), CONFIRMS with ``…_since``. ``:run_started`` (naive UTC) keeps one run
#: from confirming its own first stamp. Open Polymarket markets only. RETURNING
#: says whether the market is now confirmed. The merge base is ``{}`` unless the
#: column already holds an OBJECT: an ORM insert with ``None`` stores JSON
#: ``null`` (not SQL NULL), and ``COALESCE`` would let ``null || {...}`` turn the
#: blob into an array. Found by the real-Postgres gate, not by the fakes.
STAMP_BOOK_REFUSED_SQL = f"""
    UPDATE futures_markets
       SET market_metadata = (CASE WHEN jsonb_typeof(market_metadata) = 'object'
                                   THEN market_metadata ELSE '{{}}'::jsonb END) || CASE
             WHEN market_metadata->>'{BOOK_REFUSED_FIRST_KEY}' IS NULL
               THEN jsonb_build_object('{BOOK_REFUSED_FIRST_KEY}', {VENUE_SETTLED_NOW_SQL})
             ELSE jsonb_build_object('{BOOK_REFUSED_KEY}', {VENUE_SETTLED_NOW_SQL})
           END
     WHERE id = :mid
       AND source = 'polymarket'
       AND status = 'open'
       AND market_metadata->>'{BOOK_REFUSED_KEY}' IS NULL
       AND (market_metadata->>'{BOOK_REFUSED_FIRST_KEY}' IS NULL
            OR (market_metadata->>'{BOOK_REFUSED_FIRST_KEY}')::timestamp < :run_started)
    RETURNING market_metadata->>'{BOOK_REFUSED_KEY}' IS NOT NULL
"""

#: The two bounds #2222 added, on their own so a caller can report the
#: population they exclude rather than merely dropping it (see
#: ``SETTLED_EXCLUSION_REASON_SQL``).
#:
#: Written against the alias ``fm``. The winner sub-select uses ``fo_w`` so it
#: cannot collide with a caller's own ``fo``.
#:
#: 🔴 THE WINNER ARM IS GATED ON PROVEN MUTUAL EXCLUSIVITY (CERT-452).
#: It used to read "any outcome of this market has won ⇒ the market is over",
#: which is true of a winner FIELD and false of an independent bundle whose legs
#: resolve separately. `_write_prices` refuses only the individual settled
#: outcome; the SELECTOR was dropping the whole parent, so one settled leg froze
#: every live sibling and removed them from the alarm denominator in the same
#: instant — the quiet direction this module exists to engineer against.
#:
#: Not a hypothetical and not a zero-instance snapshot. Measured in production
#: 2026-08-30: **716** markets passed every other liveness bound and were retired
#: by the bare winner arm. **345** of them are classified by our own shape
#: classifier as NOT exactly-one-winner — "Who will win a WTA Grand Slam in
#: 2026?", "Who will win a ATP Grand Slam in 2026?", "<city> pro baseball wins
#: this season?" — and 309 of those still held live legs, **4,282 priced
#: outcomes** frozen out of refresh behind a sibling's win.
#:
#: The gate is ``shape.expected_winners = '1'``, the classifier's own positive
#: statement that exactly one of these outcomes can win (it travels with
#: ``outcome_relation: competitors`` and ``mutually_exclusive:true`` in the
#: evidence). It is written as a POSITIVE requirement wrapped in ``COALESCE`` so
#: that an unclassified or differently-classified market fails SAFE — it keeps
#: the market live and noisy rather than silently retiring it. A bare
#: ``NOT (x = '1' AND ...)`` would evaluate to NULL on absent metadata and filter
#: the row out, which is the exact inversion of the intent.
#:
#: What this costs #2222: of its named nineteen, six are proven exactly-one-winner
#: and stay retired here. ``KXGAPRIMARY1R-26MAY19`` is classified
#: ``expected_winners: null / confidence: low`` and now falls through to the venue
#: stamp — the same arm that already carries the three of the nineteen that have
#: no winner recorded at all. It is the only tier-1 market re-admitted; the other
#: 344 are tier 2+. The venue's own answer is the right authority for a market our
#: classifier cannot vouch for, which is what that arm is for.
#: The graded-winner half of :data:`SETTLED_PREDICATE_SQL`, against ``fm``.
WINNER_NOT_SETTLED_SQL = """(
             COALESCE(fm.market_metadata->'shape'->>'expected_winners', '') <> '1'
          OR NOT EXISTS (
                SELECT 1 FROM futures_outcomes fo_w
                 WHERE fo_w.market_id = fm.id
                   AND fo_w.is_winner IS TRUE
              )
       )"""

#: The venue-settled stamp half of :data:`SETTLED_PREDICATE_SQL`, against ``fm``.
VENUE_SETTLED_LIVE_SQL = f"""(
             fm.market_metadata->>'{VENUE_SETTLED_KEY}' IS NULL
          OR fm.market_metadata->>'{VENUE_SETTLED_KEY}' > {_VENUE_SETTLED_CUTOFF_SQL}
           )"""

SETTLED_PREDICATE_SQL = (
    f"\n       {WINNER_NOT_SETTLED_SQL}\n"
    f"       AND {VENUE_SETTLED_LIVE_SQL}\n"
)

#: The mutual-exclusivity gate on its own, so a caller can report WHY a market
#: was or was not eligible for the winner shortcut without restating the test.
#: One definition, the same reason this module exists.
EXACTLY_ONE_WINNER_SQL = (
    "COALESCE(fm.market_metadata->'shape'->>'expected_winners', '') = '1'"
)

#: The pre-#2222 bounds, kept verbatim and kept separate: they are the ones the
#: existing dashboards, CERT-404 G5 and the task's own comments describe.
BASE_LIVENESS_SQL = """
       fm.status = 'open'
       AND fm.source IN ('kalshi', 'polymarket')
       AND (fm.resolution_date IS NULL OR fm.resolution_date > NOW())
"""

#: The whole answer. Every selector and every guard that asks "can this market
#: be priced" composes THIS, and the guard test asserts they all do.
LIVE_MARKET_SQL = f"{BASE_LIVENESS_SQL}       AND {SETTLED_PREDICATE_SQL.strip()}\n"

#: Market-level bounds of :data:`LIVE_MARKET_SQL` without the correlated
#: ``EXISTS (SELECT 1 FROM futures_outcomes fo_w ...)`` probe, for CTE-split
#: selectors that evaluate :func:`settled_one_winner_markets_sql` once over a
#: materialized outcomes CTE instead of probing per market row.
LIVE_MARKET_WITHOUT_WINNER_PROBE_SQL = (
    f"{BASE_LIVENESS_SQL}       AND {VENUE_SETTLED_LIVE_SQL}\n"
)


def settled_one_winner_markets_sql(
    source_cte: str = "pool_outcomes",
    market_id_col: str = "fm_id",
    one_winner_col: str = "is_one_winner",
    is_winner_col: str = "fo_is_winner",
) -> str:
    """Single-pass winner arm of :data:`SETTLED_PREDICATE_SQL` over an outcomes CTE.

    Pairs with :data:`LIVE_MARKET_WITHOUT_WINNER_PROBE_SQL` and
    :data:`EXACTLY_ONE_WINNER_SQL` so CTE-split selectors compose the exact
    ``is_winner IS TRUE`` one-winner retirement rule from this module without
    running a correlated subquery per market.
    """
    return (
        f"SELECT DISTINCT {market_id_col}\n"
        f"              FROM {source_cte}\n"
        f"             WHERE {one_winner_col}\n"
        f"               AND {is_winner_col} IS TRUE"
    )

#: #4840 — THE SAME CONTRACT, ONE LEVEL DOWN: "this LEG can still be priced".
#:
#: Everything above answers it about a MARKET. This answers it about an outcome
#: row, and it exists for the reason the top of this file gives about the market
#: bound: *the writer one level down already refuses to touch a settled outcome,
#: so the selector was queueing markets whose every interesting outcome the
#: writer was going to decline.* That happened again, at the leg level:
#:
#: * ``tournament_price_refresh._write_refreshed_prices`` refuses a leg on
#:   ``is_winner IS NOT TRUE`` **and** ``resolution_source <> 'api_settlement'``;
#: * ``polymarket_condition_refresh``'s selector refused only the first.
#:
#: So a leg with ``is_winner = false`` and ``resolution_source = 'api_settlement'``
#: was selectable and unwritable. Its ``last_updated`` never advances, which makes
#: it permanently the stalest thing in its class, and the selector orders
#: ``stalest ASC`` — it pinned its market to the head of the queue forever while
#: markets below the LIMIT were never seen. **Measured on production 2026-09-10
#: 19:03Z: 365 of the first 3,600 candidates carried such a leg, and for 155 of
#: them EVERY ungraded leg was one** — nothing the writer could ever write.
#:
#: ``COALESCE(…, '')`` because ``resolution_source`` is nullable and NULL is the
#: overwhelmingly common case: a bare ``<> 'api_settlement'`` is NULL for those
#: rows, which is not TRUE, and would refuse every ungraded leg in the database.
#:
#: Alias-parameterised because the three call sites bind different table aliases
#: to the same table, and a constant that hard-codes ``fo.`` cannot be reused by
#: the probe that calls it ``fo_a`` — which is exactly how a fourth copy gets
#: typed by hand.
def writable_leg_sql(alias: str = "fo") -> str:
    """The per-leg refusal both the selector and the writer must apply.

    One definition, the same reason this module exists. ``alias`` is the SQL
    alias the caller has bound to ``futures_outcomes``.
    """
    return (
        f"{alias}.is_winner IS NOT TRUE\n"
        f"                   AND COALESCE({alias}.resolution_source, '') <> 'api_settlement'"
    )


#: The settlement badge :func:`writable_leg_sql` names. Spelled once so the SQL
#: and Python forms below cannot drift apart on a string literal.
SETTLEMENT_SOURCE = "api_settlement"


def leg_is_graded(
    is_winner: bool | None, resolution_source: str | None
) -> bool:
    """The Python twin of ``NOT writable_leg_sql()`` — "this leg has a verdict".

    #7387. A reader on ``/sport/baseball/mlb/team/…`` saw a club shown **90% to
    win its division** with **no cell at all** for reaching the playoffs, one row
    above a 76-79 side showing 6%. Division ⊆ playoffs, so the row contradicted
    itself, and the natural reading of the blank is *no data* — the exact
    opposite of the truth, which is that the club had **clinched**.

    🔴 ``is_winner`` ALONE IS NOT THE DISCRIMINATOR, and this is the whole reason
    this function exists rather than an inline ``if outcome.is_winner``. The
    column is ``default=False, server_default=text("false")`` (``models.py``), so
    ``False`` is what a row is BORN with, not something a grader decided.
    Measured on the two markets feeding the MLB column, 2026-09-20 14:3xZ: legs
    at ``current_probability`` 0.9945, 0.9830, 0.9775 all carry
    ``is_winner = false`` with ``resolution_source IS NULL``. Reading ``False``
    as "lost" would eliminate the best teams in baseball.

    So a leg has a verdict iff **``is_winner`` is TRUE** (nothing sets that by
    accident) **or** it wears the settlement badge. That is exactly the negation
    of :func:`writable_leg_sql`, which is the refusal the price writer and its
    selector already share; stating it here keeps one rule, not two.

    ``ungradeable_result`` IS NOT A VERDICT, and the carve-out is load-bearing
    rather than tidy. It is the badge
    :mod:`app.utils.kalshi_fabricated_loss` writes when it RETRACTS a loss the
    venue never declared — a tier-1 write placed over ``api_settlement``
    precisely because that settlement was never authorised. Market 266 carries 12
    such legs today, priced from 0.0100 to 0.9950. Treating "has any resolution
    source" as a verdict would republish every retracted fabrication as a hard
    ``eliminated``, which is the harm that module exists to undo.
    """
    if is_winner is True:
        return True
    return (resolution_source or "") == SETTLEMENT_SOURCE


#: Which of the two settled bounds retired a market, for the guard's exclusion
#: report. A market can satisfy both; the winner is named first because it is
#: our own reading and does not depend on an upstream being reachable.
#:
#: Must state the SAME winner test the predicate does, gate included — a reason
#: column that says ``has_winner`` about a market the predicate retired on its
#: venue stamp is a report that cannot be reconciled with the thing it reports on.
SETTLED_EXCLUSION_REASON_SQL = f"""
        CASE WHEN {EXACTLY_ONE_WINNER_SQL}
                  AND EXISTS (
                        SELECT 1 FROM futures_outcomes fo_w
                         WHERE fo_w.market_id = fm.id AND fo_w.is_winner IS TRUE
                      ) THEN 'has_winner'
             ELSE 'venue_settled' END
"""

#: The inverse of :data:`SETTLED_PREDICATE_SQL` — markets that pass every other
#: liveness bound and were retired only by #2222's two.
#:
#: A guard that silently shrinks its own denominator is a guard that can be
#: talked into green by the thing it measures. The freshness endpoint reports
#: this population and its reasons alongside its verdict, so "zero dark" always
#: arrives with "and here is what I ruled out, and why".
SETTLED_ONLY_SQL = f"NOT ({SETTLED_PREDICATE_SQL.strip()})"


def served_market_status(market) -> str | None:
    """The state a reader is told: over, once the venue's winner is recorded. (#8022)

    "Iowa Democratic Governor nominee?" printed 99%, "Resolves Nov 3, 2027" and
    "Prices update every 1-2 hours" above its own row reading "Won". The grader
    writes the winner on the leg. The market's ``status`` is written by another
    task, later or never. Every page and card that serves a market's status asks
    here, so none of them can call a decided market live.

    Read side of #8615's housekeeping rule, on the venue's own flag instead of the
    classifier's reading of it: an open market that can have only ONE winner and
    has exactly one leg the VENUE graded a winner. Everything else keeps the stored
    word, above all these:

    * a board whose legs are independent. "Golfers to win a major before 2030"
      settles one leg and trades on. 363 of the 707 open markets holding a winner
      on Sep 23 were that shape, and none of them had closed.
    * a market tied to a game. The event graph decides those (#8586).
    """
    status = getattr(market, "status", None)
    if (
        status != "open"
        or getattr(market, "mutually_exclusive", None) is not True
        or getattr(market, "event_id", None) is not None
    ):
        return status
    metadata = getattr(market, "market_metadata", None)
    shape = metadata.get("shape") if isinstance(metadata, dict) else None
    if isinstance(shape, dict) and shape.get("expected_winners") not in (None, 1):
        return status
    winners = [
        o
        for o in getattr(market, "outcomes", None) or ()
        if getattr(o, "is_winner", None) is True
    ]
    if (
        len(winners) == 1
        and getattr(winners[0], "resolution_source", None) == SETTLEMENT_SOURCE
    ):
        return "resolved"
    return status


def market_reads_settled(market, *, now=None) -> bool:
    """Is this market's contest DECIDED, for the purposes of RENDERING it?

    🔴 THE READ SIDE FAILS THE OTHER WAY FROM THE WRITE SIDE, AND THAT IS THE
    DESIGN (CERT-452). Everything above answers *is it worth asking a venue for
    this price*, and it fails OPEN — an uncertain market stays live and noisy,
    because a wrongly-excluded writer stops pricing something silently. This
    answers a different question — *may we print this as an open question* — and
    the costs are the mirror image:

    * printing a decided election as a live forecast is a false number on the
      page, which is the TRUTH pillar and the thing CERT-452 blocked on;
    * not printing a card is a visible absence.

    So this one fails toward SILENCE. It is deliberately allowed to be stricter
    than :data:`SETTLED_PREDICATE_SQL`, and the two are not interchangeable.

    Measured 2026-08-30: **305** open `politics`/`geopolitics` markets carry a
    graded winner and render today as live forecasts, the named
    `KXGAPRIMARY1R-26MAY19` (Georgia primary, one winner, three rendered
    outcomes, a 2027 resolution date) among them. This predicate hides 280 of
    them and keeps 25 — the genuine independent bundles whose other legs are
    still ungraded.

    TWO ARMS, and neither is `status`. Gotcha #33: a settled Kalshi market keeps
    ``status='open'``, so the route's ``status == 'open'`` filter has never been
    a settled test, and the future-but-wrong ``resolution_date`` is not one
    either — Georgia's says 2027.

    1. **We graded it.** An outcome is ``is_winner IS TRUE`` *and* the contest is
       one where that ends it: either the classifier vouches for exactly one
       winner (:data:`EXACTLY_ONE_WINNER_SQL`'s Python twin) or every other leg
       already carries a ``resolution_source``. Both arms are needed — Georgia
       is ``expected_winners: null, confidence: low`` and would survive the first
       alone; a live independent bundle whose legs are ungraded would be hidden
       by a bare "any winner" and must not be.

       A leg carrying the retraction (``ungradeable_result``, #1852) is NOT
       graded: it asserts no result, and the live graders overwrite it the
       moment the venue declares one. Counting it hid live independent bundles
       ("Which bills will become law in 2026?", priced that day) the same way a
       bare "any winner" would, and it is why this read could not be lent to
       /economics and /entertainment as it stood (#10320, measured 2026-10-03:
       17 open politics/geopolitics bundles and 87 economics/entertainment ones
       read settled only because of it).

       ``IS TRUE`` only, never ``= FALSE``: ``is_winner`` is nullable with
       ``default=False``, so FALSE is ambiguous between "lost" and "nobody
       looked". The same reading as everywhere else in this module.

    2. **The venue said so, twice, across the confirmation window.** The same
       stamp and the same delay the write side uses. A single bad read from an
       upstream cannot blank a card.

    Pure and defensive: an unloaded ``outcomes`` collection, absent metadata or
    an unparseable stamp all read NOT settled, so a market is never hidden by a
    shape this function failed to understand.
    """
    from datetime import datetime, timedelta, timezone

    from app.utils.kalshi_fabricated_loss import RETRACTION_SOURCE

    outcomes = list(getattr(market, "outcomes", None) or [])
    if any(getattr(o, "is_winner", None) is True for o in outcomes):
        meta = getattr(market, "market_metadata", None) or {}
        shape = meta.get("shape") if isinstance(meta, dict) else None
        exclusive = (
            isinstance(shape, dict)
            and str(shape.get("expected_winners")) == "1"
        )
        all_legs_graded = all(
            getattr(o, "is_winner", None) is True
            or getattr(o, "resolution_source", None) not in (None, RETRACTION_SOURCE)
            for o in outcomes
        )
        if exclusive or all_legs_graded:
            return True

    meta = getattr(market, "market_metadata", None) or {}
    stamp = meta.get(VENUE_SETTLED_KEY) if isinstance(meta, dict) else None
    if isinstance(stamp, str) and stamp:
        now = now or datetime.now(timezone.utc)
        try:
            seen = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
        except ValueError:
            # Same failure direction as the SQL comparison: a stamp we cannot
            # read leaves the market visible rather than silently retiring it.
            return False
        if seen <= now - timedelta(hours=VENUE_SETTLED_CONFIRM_HOURS):
            return True
    return False


def preserve_venue_settled(new_metadata, existing_column):
    """Carry the venue-settled stamp across a poll's wholesale metadata replace.

    🔴 THIS EXISTS BECAUSE THE BOUND WOULD OTHERWISE WORK BY ACCIDENT.

    Both ingest polls SET ``market_metadata`` to a freshly built dict on every
    upsert — ``"market_metadata": kalshi_metadata if kalshi_metadata else None``
    — which is a REPLACE, not a merge. Any key the poll does not know about is
    deleted the next time it touches the row, and the venue-settled stamp is
    exactly such a key.

    Measured 2026-08-30, the polls do not currently reach #2222's nineteen
    markets: ``updated_at`` on ``KXHOUSENJ11SPECIAL-26`` was unchanged across
    three hours, and the writer that HAD moved it is ``backfill_market_shapes``,
    which merges with ``||`` and is therefore safe. So the stamp survives today.

    It survives *because of the very starvation #2199 exists to fix*. The moment
    discovery coverage improves — which is the declared goal of the work this
    task belongs to — the poll reaches these rows, the blob is replaced, the
    clock resets to nothing, and #2222 comes back silently. A correctness
    property must not be held up by another bug, so the two update paths merge
    the key back instead.

    ``NULLIF(..., '{}')`` keeps the existing contract exactly: a poll with no
    metadata and no stamp to preserve still writes SQL NULL, not ``{}``. Both
    polls already collapse an empty dict to ``None`` before this point, so
    nothing that reads ``market_metadata IS NULL`` changes behaviour.

    ``existing_column`` is passed in rather than imported so this module keeps
    its zero-model-imports property. Inside an ``ON CONFLICT DO UPDATE`` set
    clause a bare column renders as the EXISTING row's value, which is what the
    merge needs (the same idiom ``tasks/polymarket.py`` already uses for its
    sub-market coalesce).
    """
    from sqlalchemy import cast, func
    from sqlalchemy.dialects.postgresql import JSONB

    # #5531 — the same REPLACE erased the hook writer's two stamps. The hook is
    # written with `hook_policy_version` and `hook_probability_at_generation` in
    # the same statement as the sentence, and `is_hook_stale` retires any hook
    # whose metadata does not say policy 2. Measured on production 2026-09-25:
    # of the 100 sentences the first post-#8487 run wrote, the 48 rows a poll
    # touched afterwards (43 Kalshi, 5 Polymarket) had lost BOTH keys and were
    # withheld from the page with their leader unchanged; the 46 untouched rows
    # were served. The poll does not change the hook, so the hook's stamps are
    # carried back exactly like the venue-settled one.
    kept = func.jsonb_strip_nulls(
        func.jsonb_build_object(
            *(arg for key in CARRIED_METADATA_KEYS for arg in (key, existing_column[key]))
        )
    )
    merged = func.coalesce(cast(new_metadata, JSONB), cast("{}", JSONB)).op("||")(kept)
    return func.nullif(merged, cast("{}", JSONB))

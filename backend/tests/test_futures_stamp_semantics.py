"""#2024 — the futures touch-stamps, and the coupling that decides whether they
may be changed.

UX-P106 item 2. `futures_markets.updated_at` and `futures_outcomes.last_updated`
are written `func.now()` UNCONDITIONALLY inside the ON CONFLICT update set of
the routine polls, so every row the poller *sees* gets a fresh timestamp whether
or not anything about it changed. Measured on production 2026-08-19/20 UTC:
**2,005 outcomes stamped fresh inside one minute, not one of which had moved.**
The stamp records that the poller ran.

#2024 offers two fixes and asks for a consumer audit before either is chosen:

    1. stamp on change (a `WHERE` / `IS DISTINCT FROM` on the upsert), or
    2. add an explicit `price_changed_at` and leave the touch-stamps alone.

** THE AUDIT REFUSES OPTION 1, AND THE EVIDENCE IS IN THIS FILE. **

`app/routes/playoffs.py` uses `outcome.last_updated` as a HARD STALENESS GATE on
the playoff grid: an outcome whose stamp predates the cutoff is `continue`d — it
does not render. Under option 1 that stamp stops advancing on any price that is
merely STABLE, so a team parked at 3% for a week would drop out of the grid.
That is not a subtle regression; it is grid blanking, on the surface the Grid
Sentinel exists to protect, caused by a change made three files away.

So this file is not a unit test of behaviour. It is the predicate that #2024's
warning could not be: *"which downstream consumers read these two columns has
not been audited"* is prose, and three separate recovery rails in this repo have
been written by people who cited a prose gotcha and still walked into it
(gotcha #35). A predicate cannot be skim-read.

WHAT IT ASSERTS, in both directions:

  * the WRITE side — the exact set of task files that stamp unconditionally. A
    new unconditional stamper reds this, so it gets considered rather than
    absorbed.
  * the READ side — the exact set of call sites that gate on `last_updated` as
    a freshness/staleness filter. A new gate reds this, because it becomes one
    more thing option 1 would break.

Either list changing is the signal to re-run the audit, not to update the list.

NOT ASSERTED HERE: that the current behaviour is correct. It is the defect
#2024 is open on. This file pins the COUPLING, so that whoever fixes the write
cannot do it without seeing the reads.
"""

from __future__ import annotations

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def _read(rel: str) -> str:
    return (BACKEND / rel).read_text(encoding="utf-8")


def _src_files(*dirs: str) -> list[str]:
    out: list[str] = []
    for d in dirs:
        for p in sorted((BACKEND / d).rglob("*.py")):
            out.append(str(p.relative_to(BACKEND)))
    return out


# ---------------------------------------------------------------------------
# WRITE side
# ---------------------------------------------------------------------------

#: #10689: price-statement FACTORIES a task executes but does not spell. The
#: Kalshi socket's row UPDATE is built once in `kalshi_price_statement.py` and
#: only its values are bound in `tasks/kalshi_ws.py`, so a census that reads
#: `app/tasks` alone would lose the writer the moment it moved. Each entry is
#: scanned exactly as a task file is; `test_ws_fast_lane_wiring` pins that the
#: socket executes the factory's statements.
_STATEMENT_FACTORIES = ("app/utils/kalshi_price_statement.py",)


def _writer_files() -> list[str]:
    return _src_files("app/tasks") + list(_STATEMENT_FACTORIES)

#: Task files that stamp a futures touch-column with an unconditional ``now()``
#: inside a routine POLL path. Measured, not guessed — see ``test_write_side``.
#:
#: ``backfill_winners.py`` and ``repair_kalshi_fabricated_loss.py`` are
#: deliberately absent: their ``last_updated = NOW()`` writes accompany a
#: RESOLUTION write (``is_winner``, ``resolution_source``,
#: ``calibration_probability``), so the row genuinely changed and the stamp is
#: honest. #2024 is about the POLLS.
POLL_STAMPERS = {
    "app/tasks/kalshi.py",
    "app/tasks/polymarket.py",
    "app/tasks/futures.py",
}

_STAMP = re.compile(
    r"""["']?(?:last_updated|updated_at|volume_updated_at)["']?\s*[:=]\s*func\.now\(\)"""
)

#: The number of unconditional touch-stamp sites per poll file, MEASURED.
#: A census rather than a boolean, so the tripwire moves when a stamp is added
#: OR removed — "is there at least one" would sit green through half a fix.
POLL_STAMP_COUNTS = {
    # 5 -> 6 (#3518/#3569). `_refresh_linked_game_books` re-prices the games we
    # have already LINKED to a live or imminent event — the population no other
    # path can reach, because the main scan never revisits an existing event
    # (`frozen` on 24 of 24 runs, 2026-09-06), `futures_price_refresh` refuses to
    # create outcomes, and the 2-minute poll is UPDATE-only and scoped to the
    # next three hours.
    #
    # THE CONSUMER RE-CHECKED RATHER THAN THE COUNT BUMPED, which is what this
    # census asks for by name: the severe consumer is `routes/playoffs.py`,
    # which drops an outcome from the playoff grid on a stale
    # `FuturesOutcome.last_updated`. The new site writes exactly that column —
    # so it can only make that gate LESS likely to drop a row, never more, and
    # only for markets linked to a game event (a playoff grid renders
    # championship fields, which carry no `event_id` and are therefore outside
    # this pass's selector entirely). It carries the conditional
    # `price_changed_at` beside the unconditional touch stamp, so a
    # refreshed-but-unmoved price still does not read as a move.
    # 6 -> 7 (#4356). `_refresh_linked_game_books` gained the one write in this
    # file that takes a price DOWN: a leg the venue has WITHDRAWN
    # (`status="inactive"`) has its stored price CLEARED. Declining to write was
    # the defect — it froze `KXNFLFIRSTTD-26SEP10SFLAR-LARNONE` at 0.390 on the
    # top row of a live NFL card after Kalshi took the outcome back.
    #
    # THE AUDIT RE-RUN RATHER THAN THE COUNT BUMPED, which is what this census
    # asks for by name. Taking the five audited consumers in turn:
    #
    #   • `routes/playoffs.py` (the severe one — a stale stamp DROPS an outcome
    #     from the grid). Out of scope by SELECTOR, the same way the 5 -> 6 site
    #     above is: this pass only ever touches markets with an `event_id`, and
    #     a playoff grid renders championship fields, which carry none. The
    #     direction is safe regardless — a fresher stamp can only make that gate
    #     more permissive, never blank a row.
    #   • `tasks/__init__.py` (`update_max_movement` nulls
    #     `probability_change_24h` once a stamp goes stale). This site would
    #     have SPARED the row and left a 24h delta describing a price that no
    #     longer exists — so the write nulls that column itself, in the same
    #     statement. That is a real finding of this audit, not a formality.
    #   • `routes/admin_judgments.py` (the #2019 sampler's price-age floor).
    #     Keys on `price_changed_at` first, and this write stamps it honestly:
    #     a price going away IS a price change (#2024). The market stays
    #     legitimately fresh on its other eighteen legs.
    #   • `routes/oscars.py` — a max() fold, insensitive either way.
    #   • `tasks/futures.py` — the odds-API poller's 24h zeroing branch, a
    #     different source's rows entirely.
    #
    # Unlike every other site in this census the stamp here is CONDITIONAL
    # (`WHERE current_probability IS NOT NULL`), so it fires once when the leg
    # is withdrawn and never restamps an unchanged row. By this file's own
    # reasoning for excluding `backfill_winners.py` — the row genuinely changed,
    # so the stamp is honest — it is arguably not #2024's surface at all. It is
    # counted anyway, because the classifier is textual and a site that hides
    # from the census is worth more trouble than one that is explained in it.
    "app/tasks/kalshi.py": 7,
    # 7 -> 9 (UX-P157, #2256). The per-condition sub-market upsert began writing
    # `volume_24h`, and its `volume_updated_at` stamp comes with it on both the
    # insert and the conflict-update path — the same pair the PARENT event
    # upsert twenty lines up has always written.
    #
    # THE AUDIT'S CONCLUSION, RE-CHECKED RATHER THAN THE COUNT BUMPED, which is
    # what this census asks for by name:
    #
    #   • The severe consumer is untouched. `routes/playoffs.py` drops an
    #     outcome from the playoff grid on a stale stamp, and it gates on
    #     `FuturesOutcome.last_updated` — a different table and a different
    #     column from `FuturesMarket.volume_updated_at`. Neither of the two new
    #     sites writes `last_updated`.
    #   • `volume_updated_at` had exactly ONE reader in the tree
    #     (`routes/calibration.py`'s zero-volume admin diagnostic) and it
    #     DISPLAYS the value; it never gates on it. Grepped, not assumed.
    #
    #     ⚠️ SUPERSEDED THE NEXT DAY, and the census is why it is written down
    #     rather than discovered later: UX-P158 gave the column a SECOND reader
    #     that DOES gate on it. `routes/tournaments._load_prices` refuses to
    #     read a NULL `volume_24h` as "nobody traded it" unless this stamp says
    #     the venue was asked within the last 24 hours. So the "when the poller
    #     last looked" semantics above are now load-bearing on a user-visible
    #     surface, and a writer that stamped this column WITHOUT having looked
    #     would put a mark on a number nobody measured. Both existing writers
    #     stamp it in the same statement that writes the figure; a future one
    #     must too.
    #   • The new sites carry #2024's own ambiguity — a conflict-update stamps
    #     on every poll whether or not the figure moved — and that is
    #     deliberate consistency with the parent row, whose semantics for this
    #     column are already "when the poller last looked". A sub-market row
    #     that meant something different from its own parent would be a second
    #     reading of one column, which is the disease #2024 is about.
    "app/tasks/polymarket.py": 9,
    # #9387: the outcome conflict arm still stamps EVERY returned quote,
    # including unchanged prices, but uses the same Python poll clock as its
    # provider anchor and the existing ORM arm instead of transaction-start
    # func.now(). This census counts SQL now() sites, hence 2 -> 1.
    # READ_SIDE_CONSUMERS rechecked: playoff cutoff, omission/expiry gates and
    # price_evidence still see a current poll-touch, not a price-change stamp;
    # the Oscars max fold and sampler fallback retain their interpretation.
    # test_futures_quote_identity_9387 drives the real poll with an unchanged
    # existing price and asserts its stamp advances to the anchor clock; it
    # also pins both INSERT/ON CONFLICT clock values at the SQL boundary.
    "app/tasks/futures.py": 1,
    # #2199: the price refresher. A FOURTH writer, and the census is why it had
    # to declare itself — it exists precisely because the three above cannot
    # reach every market they are assumed to cover.
    # 1 -> 2 (#7582). `_write_prices` gained the clear that takes a price DOWN on
    # a leg the venue still LISTS and will not QUOTE — the futures path's missing
    # equivalent of `_clear_outcome_price`, which the game poller has had since
    # #4356. It advances `last_updated` unconditionally, like every other write in
    # this file.
    #
    # THE AUDIT RE-RUN RATHER THAN THE COUNT BUMPED, as this census asks by name.
    # The severe consumer is `routes/playoffs.py`, which DROPS an outcome from the
    # grid on a stale stamp. This write can only make that gate LESS likely to
    # drop a row — it moves the stamp forward, never back. What it does do is
    # blank the row's PRICE, so the grid renders a priceable-looking outcome with
    # no number; that is the intended user-visible effect (the number was a
    # fortnight-old fossil) and it is the serve-time answer #7537 already gives
    # the same leg on the detail page. `admin_judgments.py`'s price-age floor sees
    # a fresher stamp on a priceless row, which is correct: the sampler should not
    # label a leg that has no price.
    "app/tasks/futures_price_refresh.py": 2,
    # Q460: the two WebSocket consumers. They were price writers all along —
    # they have been writing `current_probability` on the `worker-ws` dyno since
    # they shipped — and they were writing it WITHOUT either stamp. This census
    # did not catch them because a file with no `func.now()` at all is invisible
    # to it: the tripwire fires on drift in a declared count, and an undeclared
    # writer of zero stamps declares nothing.
    #
    # Measured on production 2026-08-30, which is what a missing touch-stamp
    # actually cost: live Kalshi outcomes whose price had moved SECONDS earlier
    # carried `last_updated` between 1.6 hours and 1.8 days old.
    # `routes/playoffs.py` gates the grid on exactly that column, so the rows
    # the socket kept freshest read to it as the deadest on the board.
    #
    # #10689: the Kalshi socket's stamp moved, unchanged, into the statement
    # it now builds once and binds per row; the write is the same one.
    "app/utils/kalshi_price_statement.py": 1,
    "app/tasks/polymarket_ws.py": 1,
    # #10022. `grade_open_contract_leg` stamps `last_updated` on the ONE leg a
    # venue lifecycle frame graded, with the settled price and the conditional
    # `price_changed_at` beside it — the same three columns `backfill_winners`'
    # Kalshi grader writes for the same declaration. Consumers re-checked: the
    # stamp lands only on a row that has just become GRADED, which every
    # settled reader shows as a result rather than a price, and a fresher stamp
    # can only make `routes/playoffs.py`'s stale-row drop more permissive.
    "app/tasks/ws_open_contracts.py": 1,
    # Restamps `last_updated` (plus #8265 `volume_24h` + `volume_24h_at` when
    # present) on unchanged healthy open legs once aged >12h (`UNCHANGED_RESTAMP_AFTER_S`,
    # <=2 writes/day/leg), without touching price, delta, snapshots, rerank, or
    # `moved`. Restores #2024's invariant that `last_updated` records "a poll RAN"
    # so POLLER ALIVE READ_SIDE_CONSUMERS (`playoffs.py`, `guess_daily_writer.py`,
    # `events.py`, `futures_price_refresh.py`) stop dropping flat quoted legs;
    # still gated by `fetched_at` against newer writers.
    "app/tasks/venue_poll_30s.py": 1,
    # #10090 (PR #11719 R1). `enrich_cu_v2_profiles` merged its two UPDATEs of a
    # market into one statement through a table clause, which carries no
    # `onupdate`, so the `updated_at=now()` the ORM UPDATE always added is now
    # written by name. NOT A NEW STAMP: the same column was bumped on the same
    # write before, invisibly to this textual census. It is not a price write
    # (it writes `market_metadata`/`story_key`), and it stamps
    # `FuturesMarket.updated_at`, never `FuturesOutcome.last_updated`, the
    # column every READ_SIDE_CONSUMERS gate keys on. Consumers re-checked: the
    # market-level readers (`routes/weather.py`'s stale cutoff, feed candidate
    # order, the cache `max(updated_at)` watermarks) see exactly what the parent
    # gave them; dropping the bump would have been the change.
    "app/tasks/enrich_markets.py": 1,
}


#: Fields that mark a write as a PRICE write — the poll path #2024 is about.
_PRICE_FIELDS = (
    "current_probability",
    "current_yes_bid",
    "current_yes_ask",
    "probability_change_24h",
    "volume_24h",
    "current_american_odds",
)

#: Where an update's field block starts. The stamp is classified by the company
#: it keeps INSIDE its own block, not by whatever is nearby in the file.
_BLOCK_START = re.compile(r"set_=\{|\.values\(|update_set(?:\s*:\s*dict)?\s*=\s*\{")


def _poll_stamp_sites(src: str) -> list[int]:
    """Touch-stamp sites on a PRICE write, i.e. #2024's surface.

    `backfill_winners.py` and `repair_kalshi_fabricated_loss.py` stamp
    `last_updated` too, but always alongside `is_winner` / `resolution_source`
    in a block that writes no price — the row genuinely changed, so the stamp is
    honest and they are not this issue's surface.

    The discriminator is deliberately block-scoped. A crude ±400-character
    window got this wrong in both directions on the first draft: it excluded
    `kalshi.py`'s MAIN poll upsert (a conditional `is_winner` is appended a few
    lines below the block) and would have let a resolution write through
    wherever a price happened to be mentioned nearby.
    """
    starts = [m.end() for m in _BLOCK_START.finditer(src)]
    sites: list[int] = []
    for m in _STAMP.finditer(src):
        prior = [s for s in starts if s <= m.start()]
        block = src[prior[-1] : m.end()] if prior else src[max(0, m.start() - 400) : m.end()]
        if "resolution_source" in block and not any(f in block for f in _PRICE_FIELDS):
            continue
        sites.append(src[: m.start()].count("\n") + 1)
    return sites


def test_write_side_is_exactly_the_known_poll_stampers() -> None:
    """Every file that stamps a futures touch-column on a POLL path.

    A file arriving here is a file #2024's fix has to cover. A file leaving it
    means the fix landed — at which point the audit's conclusion below has to be
    re-checked, not deleted.
    """
    found = {}
    for f in _writer_files():
        src = _read(f)
        # Scope to the futures tables; `events`/`teams` stamps are a different
        # column family with different consumers.
        if "FuturesOutcome" not in src and "futures_outcomes" not in src:
            continue
        sites = _poll_stamp_sites(src)
        if sites:
            found[f] = len(sites)

    assert found == POLL_STAMP_COUNTS, {
        "unexpected_new_stamper": sorted(set(found) - set(POLL_STAMP_COUNTS)),
        "stamper_that_disappeared": sorted(set(POLL_STAMP_COUNTS) - set(found)),
        "count_drift": {
            k: (POLL_STAMP_COUNTS.get(k), found.get(k))
            for k in set(found) | set(POLL_STAMP_COUNTS)
            if POLL_STAMP_COUNTS.get(k) != found.get(k)
        },
        "why": (
            "#2024 — this census moving means the poll touch-stamps changed. "
            "Before updating it, re-read READ_SIDE_CONSUMERS below: "
            "`routes/playoffs.py` DROPS an outcome from the playoff grid on a "
            "stale stamp, so a change-stamp blanks every merely-STABLE price."
        ),
    }


# ---------------------------------------------------------------------------
# The classifier's own negative controls — CAL-P1004 / CERT-944 FOLLOW-UP
# ---------------------------------------------------------------------------
#
# CAL-P1004 moved `_create_settled_market`'s conflict path to
# `set_={"last_updated": func.now(), **graded_cols}`, and this census went 5 -> 6
# because `resolution_source` was no longer spelled inside the block. The grader
# read that as the classifier misfiring on a resolution-only stamp and asked for a
# genuine-price-stamp negative control instead of a bumped count.
#
# THE COUNT WAS NOT BUMPED, AND THE CLASSIFIER WAS NOT LOOSENED — because on that
# diff it was not misfiring. With an empty `graded_cols` (the venue silent, which
# is the entire point of CAL-P1004) that `set_` reduced to a BARE
# `last_updated = func.now()` on a row where nothing else changed. That is a real
# poll touch-stamp and #2024's exact surface, so the census was reporting a true
# semantic change, not a textual artefact. The production fix restores the
# resolution-only property in fact: the conflict path is now
# `on_conflict_do_update` when the venue answered and `on_conflict_do_nothing`
# when it did not.
#
# What the FOLLOW-UP is owed regardless is proof that the classifier can still
# tell the two apart, in BOTH directions, on synthetic blocks rather than on
# whatever the tree happens to contain today. That is these four.


def test_classifier_counts_a_genuine_price_stamp() -> None:
    """POSITIVE control: a price write that stamps IS #2024's surface."""
    src = (
        "stmt.on_conflict_do_update(\n"
        "    set_={\n"
        '        "current_probability": prob,\n'
        '        "last_updated": func.now(),\n'
        "    },\n"
        ")\n"
    )
    assert len(_poll_stamp_sites(src)) == 1


def test_classifier_ignores_a_resolution_only_stamp() -> None:
    """NEGATIVE control: a grade write that stamps is honest, not a touch-stamp."""
    src = (
        "stmt.on_conflict_do_update(\n"
        "    set_={\n"
        '        "is_winner": won,\n'
        '        "resolution_source": "api_settlement",\n'
        '        "last_updated": func.now(),\n'
        "    },\n"
        ")\n"
    )
    assert _poll_stamp_sites(src) == []


def test_classifier_counts_a_bare_stamp_with_no_company_at_all() -> None:
    """The case CAL-P1004 briefly created. A lone stamp is a touch-stamp.

    This is the control that decides the disagreement above, so it is spelled out
    rather than folded into the positive case: a block naming NEITHER a price nor
    `resolution_source` must still be counted. A classifier that excused it would
    have sat green through exactly the regression CI caught.
    """
    src = 'stmt.on_conflict_do_update(\n    set_={"last_updated": func.now()},\n)\n'
    assert len(_poll_stamp_sites(src)) == 1


def test_classifier_counts_a_grade_write_that_also_moves_a_price() -> None:
    """A block doing both is a price write; `resolution_source` does not excuse it."""
    src = (
        "stmt.on_conflict_do_update(\n"
        "    set_={\n"
        '        "is_winner": won,\n'
        '        "resolution_source": "api_settlement",\n'
        '        "current_probability": prob,\n'
        '        "last_updated": func.now(),\n'
        "    },\n"
        ")\n"
    )
    assert len(_poll_stamp_sites(src)) == 1


# ---------------------------------------------------------------------------
# READ side — the reason option 1 is refused
# ---------------------------------------------------------------------------

#: Call sites that gate on ``last_updated`` as a FRESHNESS filter, i.e. that
#: read it as "the poller is alive" rather than "this price is fresh". These are
#: what option 1 would break.
#:
#: The severe one is ``routes/playoffs.py``: a stamp older than the cutoff drops
#: the outcome from the playoff grid entirely.
#:
#: The reading recorded against each is the deliverable #2024's acceptance lists
#: FIRST ("each one's intended reading recorded"), and it is what decides the
#: design: the set is MIXED, so no single meaning for the column can serve it.
READ_SIDE_CONSUMERS = {
    "app/routes/playoffs.py": (
        "POLLER ALIVE — grid staleness gate. An outcome whose stamp predates the "
        "cutoff is `continue`d and does NOT render. This is the veto on option 1: "
        "a change-stamp blanks every stable price out of the playoff grid."
    ),
    "app/routes/admin_judgments.py": (
        "PRICE FRESH — the #2019 labeling sampler's price-age floor. The consumer "
        "#2024 was found through, and the one that is WRONG today: it is filtering "
        "on a stamp that says the poller ran."
    ),
    "app/utils/futures_quote_freshness.py": (
        "POLLER ALIVE — #12633's shared selection/guard predicate requires "
        "a recent last_updated on the same outcome as a recent chart point. "
        "It also keeps an old, still-priced writable sibling due even when "
        "another outcome is fresh. The task selectors and source-health "
        "guards call this helper rather than comparing the stamp themselves. "
        "A chart keepalive alone is not a quote observation. An unchanged "
        "successful venue read advances last_updated and clears this darkness "
        "without advancing price_changed_at; the real PostgreSQL guard and "
        "Governor writer cases in test_futures_price_refresh_writes_pg prove "
        "both directions. Under option 1, a stable quoted field would remain "
        "dark forever. This shared selection predicate never hides or rewrites "
        "a price; all existing writer semantics and consumer gates are unchanged."
    ),
    "app/routes/oscars.py": (
        "NEITHER — `outcome.last_updated > existing_ts` is a max() fold over "
        "nominees to display 'last updated'. Insensitive to the change either way, "
        "but it is a comparison site and is recorded so the set is complete."
    ),
    # ── THE SCAN WAS WIDENED TO app/tasks, AND THAT FOUND A HOLE ─────────────
    #
    # lane1 Q482 (item 12) added a stamp gate and the census could not see it,
    # because the scan covered only `app/routes` and `app/utils`. Widening it
    # surfaced a SECOND consumer that had been outside the audit since before
    # #2024 was filed. Both mutate data on the strength of the stamp, which
    # makes them the most consequential readings in this dict — a route that
    # mis-gates renders wrongly for one request; these two WRITE.
    #
    # The list was widened rather than the new entry waived: a census that stops
    # at a directory boundary is satisfied by a sibling call site one package
    # over, which is the failure mode this file exists to prevent.
    "app/tasks/__init__.py": (
        "POLLER ALIVE — `update_max_movement`'s expiry sweep. A row whose stamp "
        "predates the movement window has its `probability_change_24h` set to "
        "NULL, because a delta nothing has written cannot describe the last 24 "
        "hours. Under option 1 a merely-STABLE price would stop advancing its "
        "stamp and lose an honest ~0 delta — harmless in value, but it would "
        "also spare genuinely dead rows whose last write happened to change "
        "something, which inverts the sweep."
    ),
    "app/tasks/futures.py": (
        "POLLER ALIVE — the odds poller zeroes an outcome the API has stopped "
        "returning, but only once nothing has written it for 24h, so a "
        "transient omission cannot zero a live price. Under option 1 a stable "
        "price that the API keeps returning would age into this branch and be "
        "zeroed. PRE-EXISTING and unaudited until Q482 widened the scan."
    ),
    "app/tasks/backfill_winners.py": (
        "MARK AGE — #6564's days of asking again. When Polymarket says a match "
        "was called off, `_record_no_winner` writes the no-result mark and "
        "`last_updated = NOW()` in one statement, and the stuck query asks the "
        "venue about that leg again while the stamp is under "
        "`_VOID_RECHECK_DAYS` old, so a winner stated late still lands. The "
        "stamp is read as 'when was this mark written'. A leg that carries the "
        "mark is never marked again, so a second 'called off' writes nothing "
        "and does not start the days over (`test_what_is_asked_again` drives "
        "this on real PostgreSQL). Under option 1 the stamp would stay at the "
        "mark, which is this very reading, so option 1 does not invert it. "
        "Under today's touch-stamp a poll that still writes the leg keeps the "
        "days from ending: one more look at the venue per pass, never a wrong "
        "number. The gate only picks the rows to ask about; what is written "
        "after that is the venue's own answer."
    ),
    "app/tasks/futures_price_refresh.py": (
        "POLLER ALIVE — #12633's selectors and remaining-stale count now require "
        "the same recent observation beside a recent chart point before "
        "suppressing a recheck. Under option 1 stable prices would be reselected "
        "forever. The existing writer stamps every real unchanged quote; "
        "keepalives never advance that row clock. Also #7582's clear: "
        "`FuturesOutcome.last_updated < "
        "stale_before` is the seven-day grace (`OBSERVATION_LAG_DAYS`) before a "
        "leg the venue lists and will not quote has its price taken down. Under "
        "option 1 this INVERTS, and it is the subtlest inversion in the dict "
        "because the arm's own gate hides it. The clear reaches only legs the "
        "venue refused to price on THIS pass, so a stable-but-quoted leg never "
        "enters it and the obvious failure cannot happen. What can: option 1 "
        "redefines the gate from 'nobody has priced this in a week' to 'nobody "
        "has MOVED this in a week', and a low-liquidity season future parked at "
        "3% satisfies the second within days of satisfying neither. The moment "
        "its book empties, the grace it was owed has already elapsed and the "
        "price comes down at once — on exactly the shelf `prices_have_stopped` "
        "took a separate constant to spare (its own census: 601 markets blocked "
        "at two days, 107 at fourteen). The grace is the whole safety margin of "
        "this arm, so a change that silently shortens it to zero is the hazard."
    ),
    "app/tasks/kalshi_resolution_sweep.py": (
        "POLLER ALIVE — #5024's live arm. `NOT EXISTS (… fo.last_updated >= "
        ":stale_touch_floor)` reaches a LIVE market no leg of which has been "
        "touched inside `LIVE_STALE_TOUCH_MINUTES`, on the reading that the "
        "venue stopped quoting it because the question is already decided — "
        "the ladder then stops printing as live. The stamp's age was measured "
        "against the venue's own `close_time` and tracks it to the poll "
        "cadence (20/20, 19/20, 16/17, 13/14 min), which is why it reads the "
        "settlement rather than merely correlating with it. Under option 1 "
        "this is the worst inversion in the dict: a market whose prices are "
        "simply STABLE during play would stop advancing its stamp, age past "
        "the floor while the game is still being played, and be flipped to "
        "settled — the arm would manufacture the exact defect #5024 exists to "
        "remove, on live games, instead of removing it. It is also the one "
        "consumer here whose write is READER-FACING within minutes."
    ),
    "app/utils/price_evidence.py": (
        "POLLER ALIVE — #8464's `price_evidence`. A lone Polymarket 0.500 is "
        "served `tradeable_book` only when each cited market's stored book was "
        "written with the reading or LATER (`last_updated >= updated_at`) and "
        "is still tight and still brackets the number; otherwise the page "
        "withholds it ('No price yet'). Read-only, reader-facing. The first "
        "cut compared with `==`, which this scan cannot see, so it sat outside "
        "the audit until the repair's docstring spelled the `>=`. Under option "
        "1 a book whose price holds steady would stop advancing its stamp "
        "while the reading is re-stamped, fall behind it and read `unproven` "
        "— every stable genuine pick'em withheld. That fails closed (no wrong "
        "number, a missing one), but it is the same shape as the defect the "
        "`>=` repaired."
    ),
    "app/utils/kalshi_price_statement.py": (
        "POLLER ALIVE — 29b2c2ea9b's repeat skip. The Kalshi socket's typed "
        "price UPDATE writes a row only when the run forces its first "
        "observation, the price or book moved, or `last_updated <= now() - "
        "KALSHI_REPEAT_REFRESH_SECONDS` (30 s): a repeated quote renews the "
        "stamp at most every 30 s instead of locking and rewriting the row at "
        "socket cadence. The stamp is read as 'something wrote this row "
        "recently'. Under option 1 a stable price would never advance it, so "
        "every repeated tick past 30 s would satisfy the predicate, take the "
        "row lock and write — the skip collapses into the write-every-repeat "
        "load it removed, on exactly the live games it exists to spare. No "
        "wrong number reaches a reader; the cost is lock and write churn."
    ),
    "app/tasks/kalshi.py": (
        "WRITE ORDER — record_kalshi_ask_ceilings compares last_updated and "
        "price_changed_at with the poll fetch time to protect a newer quote, "
        "and its write can only keep or clear an existing probability, so "
        "an incorrect stamp cannot turn the ask into a displayed number."
    ),
    "app/tasks/venue_poll_30s.py": (
        "POLLER ALIVE — #10090's 30-second venue poll. Its write (through "
        "`futures_price_refresh._write_prices`) requires `last_updated < "
        "fetched_at`, the database clock just before the venue read was sent, "
        "read as 'no other writer touched this row since our read': a socket "
        "write that landed during the read wins and the poll writes no chart "
        "point. Under option 1 a socket quote that REPEATS would not advance "
        "the stamp, so the poll could rewrite the row with its own read — of "
        "the same price, since a moved price still stamps. No wrong number; "
        "the guard only loses its ability to tell a repeat from silence."
    ),
    "app/tasks/venue_poll_pm_tail.py": (
        "POLLER ALIVE — #10090's 3-minute Polymarket tail rotation, its P4 "
        "agreement counters only. A row stamped within 60 s of the book read is "
        "the reference the sweep is graded against (`tail_agree` / "
        "`tail_disagree`); an older one is `tail_unreferenced`. Its WRITES are "
        "gated by `_write_prices`' own `fetched_at` guard, read as in the "
        "30-second poll's entry above. Under option 1 a socket quote that "
        "repeats would not advance the stamp, so a leg the socket is holding "
        "steady reads as unreferenced: fewer graded legs, no wrong number and "
        "no write decided by it."
    ),
    "app/utils/guess_daily_writer.py": (
        "POLLER ALIVE — #14482's nightly `/guess` writer selects open "
        "outcomes whose `last_updated >= reference_time - MAX_OUTCOME_AGE` (48h) "
        "so candidates reflect active poller reads (the same reading as "
        "`guess_daily`'s morning freeze gate), never `price_changed_at`. Under "
        "option 1 a steady, actively quoted market whose price holds unchanged "
        "past 48h would lose its fresh touch-stamp and be dropped from the "
        "writer's pool."
    ),
    "app/routes/events.py": (
        "POLLER ALIVE — #15578's number-search pool prefilter selects open "
        "futures markets having at least one outcome with `last_updated >= "
        "now - NUMBER_SEARCH_MAX_QUOTE_AGE` (48h), matching `number_search.py`'s "
        "48h active-quote gate rather than `price_changed_at`. Under option 1 "
        "a steady, actively quoted market whose price holds unchanged past 48h "
        "would be dropped from the 400-market pool."
    ),
}

_GATE = re.compile(r"last_updated\s*(?:<|>=|<=|>)\s*")


def test_read_side_consumers_are_exactly_the_audited_set() -> None:
    """Every place a stamp COMPARISON is made against the futures columns.

    A new entry here widens the blast radius of #2024's option 1. It is not a
    list to keep current; it is a list whose growth is the finding.

    ⚠️ `app/tasks` is in scope since Q482. It was not before, and the omission
    was invisible: the dict claimed to hold "the exact set of call sites" while
    two data-mutating consumers sat one package outside the scan.
    """
    found = {
        f
        for f in _src_files("app/routes", "app/utils", "app/tasks")
        if _GATE.search(_read(f))
    }
    assert found == set(READ_SIDE_CONSUMERS), {
        "unaudited_new_consumer": sorted(found - set(READ_SIDE_CONSUMERS)),
        "consumer_that_disappeared": sorted(set(READ_SIDE_CONSUMERS) - found),
        "why": "#2024 — each of these is a consumer whose reading option 1 could invert",
    }


def test_the_audited_readings_disagree_with_each_other() -> None:
    """The audit's conclusion, as an assertion rather than a paragraph.

    Both readings — "the poller is alive" and "this price is fresh" — are live
    on the SAME column. That is the whole finding: there is no value the column
    can take that satisfies both, which is why #2024's option 2 (a separate
    `price_changed_at`) is the fix and option 1 is refused.
    """
    readings = {v.split(" —")[0] for v in READ_SIDE_CONSUMERS.values()}
    assert {"POLLER ALIVE", "PRICE FRESH"} <= readings, (
        "One of the two conflicting readings left the audit. If only one "
        "reading survives, option 1 (stamp on change) may now be safe — re-run "
        f"the audit rather than assuming. readings={sorted(readings)}"
    )


def test_the_playoff_grid_really_does_drop_a_stale_outcome() -> None:
    """The specimen behind the refusal, asserted rather than described.

    If this stops being true the refusal weakens and #2024's option 1 gets
    cheaper — so it is checked, not trusted.
    """
    src = _read("app/routes/playoffs.py")
    window = src[src.index("_stale_skipped += 1") - 400 : src.index("_stale_skipped += 1") + 60]
    assert "last_updated" in window, "the grid's stale gate no longer reads last_updated"
    assert "continue" in window, "the grid's stale gate no longer DROPS the outcome"


def test_futures_outcome_timestamp_columns() -> None:
    """#2024's central claim, held to the schema rather than to memory.

    ── THIS TEST RED WHEN THE COLUMN LANDED, WHICH IS WHAT IT WAS FOR ─────────

    UX-P106 wrote it asserting `FuturesOutcome` had NOTHING that answers price
    freshness — no timestamp but `opening_captured_at` and the touch-stamp — and
    said in its own docstring: *"when the column lands, this test is the one
    that should red."* UX-P107 landed it and it did.

    So it flips rather than being deleted. The claim it now pins is the one that
    replaced it: `price_changed_at` exists, and `last_updated` is still there
    beside it, unnarrowed, because `routes/playoffs.py` gates the grid on it.

    ── IT RED A SECOND TIME WHEN `volume_24h_at` LANDED (#7747) ───────────────

    Which is again what it is for: a fourth stamp on this table is exactly the
    event this enumeration exists to stop passing silently. Flipped again rather
    than loosened — the set is still exhaustive, so a fifth stamp reds it too.

    `volume_24h_at` records when the VENUE'S 24-HOUR VOLUME was observed, which
    is a third distinct question from the three already here, and it is a
    separate column for the same reason #2024 refused option 1. #7747's consumer
    withholds a price when that figure reads zero, so it must know the reading is
    current; borrowing `last_updated` would let any writer that touches only the
    touch-stamp (the resolution writes, the withdrawal clears) present a
    three-day-old zero as a reading taken minutes ago. That ship was BLOCKed
    twice for conflations of exactly this shape before the column was added.
    """
    from app.models.models import FuturesOutcome

    timestamps = {
        c.name
        for c in FuturesOutcome.__table__.columns
        if str(c.type).startswith("TIMESTAMP") or "DateTime" in str(type(c.type))
    }
    assert timestamps == {
        "opening_captured_at",
        "last_updated",
        "price_changed_at",
        "volume_24h_at",
    }, f"FuturesOutcome's timestamp columns changed. found={sorted(timestamps)}"

    # NULLABLE, and they must stay so. Both are populated forward by the polls; a
    # NOT NULL with a server_default would stamp every historical row with the
    # deploy time — a fabricated answer to "when did this price last move" or
    # "when did we last ask the venue about this leg's volume", which is gotcha
    # #53 written into a schema. Asserted for BOTH stamps, because the newer one
    # carries the sharper consequence: a fabricated volume stamp makes a stale
    # zero look fresh, and a fresh zero WITHHOLDS A PRICE.
    for name in ("price_changed_at", "volume_24h_at"):
        column = FuturesOutcome.__table__.c[name]
        assert column.nullable is True, f"{name} must stay nullable"
        assert column.server_default is None, f"{name} must carry no server default"


#: Every price-writing site that must maintain `price_changed_at`, MEASURED.
#: A census rather than a boolean for the same reason as `POLL_STAMP_COUNTS`:
#: a new price writer that forgets the stamp is a provider whose column quietly
#: goes stale while the other two look healthy.
PRICE_CHANGE_STAMPERS = {
    # 2 -> 3 (#3518/#3569): `_refresh_linked_game_books`' re-price of a linked
    # game's leg. Written through the same `price_changed_at_value` helper as
    # every other writer of this column, so the two Kalshi price paths cannot
    # leave "the price moved" meaning two different things.
    # 3 -> 4 (#4356): the withdrawn-leg CLEAR in the same function. It stamps
    # the change with `None` as the new price, exactly as the main poll's
    # null-out block does — a price GOING AWAY is a price change, and it is the
    # only one that write makes. Through the shared helper for the reason above:
    # this is now the third Kalshi path that can move the column, and a fourth
    # reading of "the price moved" is what #1951 forbids.
    # 4 -> 5 (#5246 / CERT-2637): `_create_settled_market`'s conflict path. That
    # arm is a RESOLUTION write, and since #5246 it carries the resolved price —
    # 1.0 or 0.0 — beside the verdict, because a leg the venue has called must
    # not keep the last number anyone paid for it. Through the shared helper for
    # the reason above; a settled price is still a price MOVE.
    # 5 -> 6 (#5246 / CERT-2641): `_poll_kalshi_markets`' settled arm. The
    # 2-hourly poll grades through `graded_columns` and, until now, wrote the
    # live quote beside the verdict in the same statement. When the venue has
    # answered, the price IS the answer, so that arm re-stamps against the
    # terminal 1.0/0.0 — through the shared helper, for the reason above.
    # 6 -> 7 (#13738): record_kalshi_ask_ceilings clears unsupported quotes
    # and uses the shared helper to record a probability going away.
    "app/tasks/kalshi.py": 7,
    # 3 -> 4 (#9399): `_withdraw_book_refuted_legs`' CLEAR of a stored price the
    # leg's current book prices out. Stamped with `None` as the new price through
    # the shared helper, exactly as #4356's withdrawn-leg clear in `kalshi.py` —
    # a price going away IS a change.
    "app/tasks/polymarket.py": 4,
    "app/tasks/futures.py": 1,
    # #5246 / CERT-2637: `_backfill_kalshi_winners`' Core update. It is one of
    # the LIVE Kalshi settlement graders — the first version of #5246 patched
    # only the retired `_resolve_winners_only` and was inert on every path a
    # reader's row travels. The raw-SQL graders in this file maintain the same
    # column through `settled_price_set_sql`, which spells the identical
    # predicate in SQL because a `text()` UPDATE cannot take a Core clause.
    # #1853: + `_grade_from_archive`, the same grader's archive arm, writing the
    # live arm's own settled values (dormant unless `archive_requests` > 0).
    "app/tasks/backfill_winners.py": 2,
    # #2199. Its one price write carries the conditional change-stamp beside the
    # unconditional touch-stamp, so a refreshed-but-unmoved price does not read
    # as a move — `routes/playoffs.py` drops an outcome from the grid on a stale
    # stamp, and this writer's whole cohort is the tier-1 championship fields
    # that grid renders.
    # 1 -> 2 (#7582): the venue-unpriced CLEAR in the same function, stamping the
    # change with `None` as the new price — exactly as #4356's withdrawn-leg clear
    # in `kalshi.py` does, and for the reason `price_changed_at_value`'s docstring
    # gives in its own words: "a price going away IS a change".
    #
    # 🔴 THIS FILE STAMPS ITS CLEAR WHERE `prediction_market_matching.py` DOES NOT,
    # and the divergence is the rule rather than an exception to it. That file is
    # in `KNOWN_UNSTAMPED` because the ordinary price MOVE beside its clear does
    # not stamp either, so stamping only the clear would make the column mean
    # "when this price went away" for one writer and nothing for the writer next
    # to it. Here the reverse is true — the move forty lines up stamps — so an
    # unstamped clear would be the single unstamped write in the file. Both
    # choices follow one principle: within a file, the column means one thing.
    # 2 -> 3 (#9220): the GRADE of a leg the venue settled on a still-open board
    # (a finalized series leg beside live siblings). A resolution write that
    # carries the terminal 1.0/0.0 beside the verdict, like #5246's two in
    # `kalshi.py` above — a settled price is still a price MOVE, so it stamps
    # through the shared helper. Its `last_updated` stamp sits in a block that
    # spells `resolution_source`, so `POLL_STAMP_COUNTS` is unchanged and none of
    # the audited `last_updated` readers sees a new poll touch-stamp.
    "app/tasks/futures_price_refresh.py": 3,
    # Q460: the WebSocket consumers, now routed through the shared helper like
    # every other price writer. They are the FASTEST-moving writers of this
    # column — sub-second, versus the polls' 120s — so they are also the ones
    # whose absence made `price_changed_at` least able to answer its own
    # question for Kalshi and Polymarket game markets.
    # #10689: Kalshi's stamp lives in the statement the socket builds once.
    "app/utils/kalshi_price_statement.py": 1,
    # #9934: + the withdrawal of a held price a wide book priced out (a price
    # going away is a move).
    "app/tasks/polymarket_ws.py": 2,
    # #4958: DataGolf, the writer this census could never have named. The
    # tripwire fires on DRIFT IN A DECLARED COUNT, and a file that calls the
    # helper zero times declares nothing — the same blind spot Q460 records two
    # entries above for the WebSocket consumers, hit a second time. Measured on
    # production 2026-09-11 before the fix: **57,103 DataGolf legs, 0 stamped,
    # ever**, 52,031 of them written in the previous 24 hours. Golf outrights
    # are the DataGolf surface, so `price_changed_at` could not answer its own
    # question for any of them.
    #
    # FOUR sites, and the two that are not obvious are the point: the
    # pre-tournament and in-play price updates, plus the two stale loops that
    # NULL a withdrawn player's price. A price going away is a price change —
    # the same reading `kalshi.py`'s null-out block takes, and the reason its
    # count is 4 rather than 2.
    #
    # THE CONSUMERS RE-CHECKED RATHER THAN THE COUNT BUMPED, which is what this
    # census asks for by name. This ship adds no `last_updated` stamp (DataGolf
    # already wrote that column, with a Python datetime rather than `func.now()`,
    # which is why the file is absent from POLL_STAMP_COUNTS above and stays
    # absent). So of the audited readings: `routes/playoffs.py`'s grid gate,
    # `tasks/__init__.py`'s movement-window sweep and `tasks/futures.py`'s 24h
    # zeroing all read `last_updated` and see nothing new. The one consumer that
    # reads THIS column, `routes/admin_judgments.py`'s price-age floor, gains
    # 57k rows that can finally answer it — previously they fell through its
    # `last_updated` fallback, which for a five-minutely poller means every golf
    # leg read as freshly-priced whether or not anything had moved.
    #
    # Written through the shared helper, and by ORM attribute assignment rather
    # than a Core mapping — the first site in the tree to do so. The round trip
    # for that shape is proven in `test_datagolf_price_changed_at_4958.py`, and
    # `test_price_stamp_writer_scan_4958.py` is the complement to THIS census:
    # this one counts the files that call the helper, that one finds the write
    # sites that need it and do not have it (nine remain, filed as #5192).
    "app/tasks/datagolf.py": 4,
    # #10022: the open-contract per-leg grader writes the settled price (1.0 /
    # 0.0) the way `backfill_winners`' Kalshi grader does, stamp included.
    "app/tasks/ws_open_contracts.py": 1,
    # #12633's new conditional binary-child write maintains the move stamp.
    # The pre-existing legacy poll/clear debt stays in #5192's site ledger.
    "app/tasks/prediction_market_matching.py": 1,
}


def test_every_price_writer_maintains_price_changed_at() -> None:
    """The writer half of #2024's option 2.

    Pairs with `test_write_side_is_exactly_the_known_poll_stampers`: that census
    counts the UNCONDITIONAL touch-stamps (which are correct and must stay),
    this one counts the CONDITIONAL price-change stamps beside them. The two
    together are the statement that the columns now mean different things.
    """
    found = {}
    for f in _writer_files():
        n = _read(f).count("price_changed_at_value(")
        if n:
            found[f] = n
    assert found == PRICE_CHANGE_STAMPERS, {
        "writer_missing_the_stamp": sorted(set(PRICE_CHANGE_STAMPERS) - set(found)),
        "unexpected_new_writer": sorted(set(found) - set(PRICE_CHANGE_STAMPERS)),
        "count_drift": {
            k: (PRICE_CHANGE_STAMPERS.get(k), found.get(k))
            for k in set(found) | set(PRICE_CHANGE_STAMPERS)
            if PRICE_CHANGE_STAMPERS.get(k) != found.get(k)
        },
        "why": "#2024 — a price writer without the change-stamp leaves the column stale for that provider only",
    }


def test_there_is_exactly_one_change_stamp_predicate() -> None:
    """#1951's rule, applied before the second copy exists rather than after.

    Five call sites across three poll tasks. A second inlined `case(...)`
    comparing a price would be a predicate free to drift — and a drifted
    change-detector does not throw, it just stops stamping.
    """
    import re

    inline = [
        f
        for f in _writer_files()
        if re.search(r"price_changed_at[\"']?\s*[:=]\s*case\(", _read(f))
    ]
    assert inline == [], f"inline change-stamp predicate in {inline}; use price_change_stamp"


def test_the_index_is_not_in_the_migration_chain() -> None:
    """Gotcha #31, as a predicate.

    UX-P106 measured `Seq Scan on futures_outcomes, total cost 156,591` on the
    sampler's own price-age predicate — the column has no index. The fix is a
    manual `CREATE INDEX CONCURRENTLY` run by the Integrator, NOT a migration:
    concurrent index builds hang Heroku's ~5-minute release phase (the May 22
    `odds_snapshots` outage) and a non-concurrent one locks the table against
    the live pollers.

    The pull to "just add it to the migration while we're here" is exactly what
    caused that outage, so it is checked rather than trusted. The DDL is
    recorded in the migration's docstring for whoever runs it.
    """
    import re
    from pathlib import Path

    #: ── A RATCHET, NOT A CLEAN GATE, AND THE REASON IS A REAL FINDING ────────
    #:
    #: Writing this guard turned up TWO MIGRATIONS ALREADY IN THE CHAIN that do
    #: exactly what gotcha #31 forbids — `op.execute("COMMIT")` to escape the
    #: transaction, then `CREATE INDEX CONCURRENTLY` — on `futures_markets` and
    #: `events`, two of the largest tables in the database.
    #:
    #: They are grandfathered rather than fixed. Gotcha #8: a migration that has
    #: already run on Heroku must never be altered, and these have. The risk they
    #: carry now is not a re-run, it is PRECEDENT — they are what the next person
    #: greps for and copies, which is one of the ways #31 keeps recurring. So
    #: they are named here with the reason, and a THIRD one reds.
    #:
    #: (`4623658a2704` is deliberately absent: its body is `pass` and the DDL
    #: lives in a comment for manual application — the pattern this queue
    #: followed, and the one that is correct.)
    GRANDFATHERED = {"add_market_tags.py", "add_taxonomy_tags.py"}

    def _executed(src: str) -> str:
        """Source with docstrings and comments removed — what actually runs.

        A first draft split on `\"\"\"` and took the tail, which flagged
        `4623658a2704` for RECORDING the DDL in a comment. A guard that cannot
        tell an executed statement from a written-down one teaches the next
        reader to stop writing the deploy step down.
        """
        src = re.sub(r'"""(?:.|\n)*?"""', "", src)
        src = re.sub(r"'''(?:.|\n)*?'''", "", src)
        return "\n".join(re.sub(r"#.*$", "", line) for line in src.split("\n"))

    versions = Path(BACKEND / "alembic/versions")
    offenders = sorted(
        p.name
        for p in versions.glob("*.py")
        if p.name not in GRANDFATHERED and re.search(r"CONCURRENTLY", _executed(p.read_text(encoding="utf-8")), re.I)
    )
    assert offenders == [], (
        f"CONCURRENTLY index build inside a migration: {offenders}. Gotcha #31 — "
        "this hangs Heroku's release phase and takes the app down (May 22, "
        "odds_snapshots). Record the DDL in the docstring and apply it manually."
    )

    migration = _read("alembic/versions/add_outcome_price_changed_at.py")
    assert "ix_futures_outcomes_last_updated" in migration, (
        "the manual index DDL left the migration's docstring — it is the only "
        "place the deploy step is written down"
    )
    body = migration.split('"""')[-1]
    assert "create_index" not in body, "the index was moved into the migration body"


def test_the_reader_switch_is_DISCHARGED() -> None:
    """** THE DEBT IS PAID, AND THE REMINDER IS INVERTED RATHER THAN DELETED. **

    UX-P107 wrote this as `test_the_reader_switch_is_still_OWED` and said in its
    own body: "When it lands, this test reds and gets deleted." It landed in
    UX-P108 and it did red. It is inverted in place instead, so #2024's whole
    life — writer, named residual, reader — stays legible in one file rather
    than ending in a deletion nobody can find later.

    ** AND P107 CALLED THE HAZARD CORRECTLY: ** "the new column is populated
    forward, so every row not yet re-polled reads NULL, and a bare
    `price_changed_at >= cutoff` would silently empty the sampler." That is
    exactly what the shipped policy avoids — NULL is UNKNOWN, never STALE
    (gotcha #53), so an unstamped row falls back to `last_updated` and the
    deploy is a no-op on day one.

    The BEHAVIOUR of that policy is asserted in
    `tests/test_taste_price_freshness_null_policy.py`, which compiles the real
    query and kills the two mutants that matter. This test only holds the two
    structural facts that make it true: the new column is read, and the old one
    is still present as the fallback.
    """
    source = _read("app/routes/admin_judgments.py")
    assert "price_changed_at" in source, (
        "admin_judgments.py stopped reading `price_changed_at` — the #2024 "
        "reader switch has been reverted. `last_updated` alone cannot see an "
        "actively-polled market whose price has not moved in three months."
    )
    assert "last_updated" in source, (
        "the `last_updated` FALLBACK is gone from admin_judgments.py. It is "
        "what keeps a never-re-polled row (price_changed_at IS NULL) in the "
        "sampler — without it the taste strata empty on deploy, which is the "
        "failure UX-P107 named when it left this reminder."
    )

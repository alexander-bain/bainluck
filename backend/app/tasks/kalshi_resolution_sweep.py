"""The Kalshi resolution-window sweep — the repair, in the app, on a beat.

CAL-P998 / D47. Moved verbatim out of
``backend/scripts/backfill_kalshi_resolution_window.py``; that script is now the
attended CLI over this module and restates nothing. The move is what makes the
last open line of #2771 buildable:

    > **The sweep is scheduled, not attended.** The population refills daily; a
    > one-off cannot hold it. That half is NOT in this branch.

A Celery task cannot import from ``scripts/`` — it is not on the dyno's path —
so as long as the repair lived there the only way to run it was for a human to
run it, and the measurement says nobody did: 5,143 sealed rows on 2026-09-03
05:00Z, **5,137** at 22:0xZ the same day. The population is not draining, and
every one of those rows renders a dead last-trade price as a live probability
the moment the venue finalizes it (gotcha #33, #2660's card).

WHAT THE SWEEP IS FOR, in one sentence: settled-at-the-venue is a fact
regardless of what date we are holding, and the row we hold must converge onto
the venue's ``close_time`` rather than sit forever on its legal backstop.

Everything about the predicate, the ordering, the retention floor and the
zero-yield discipline is documented at its definition below and was ratified by
CERT-766 / CAL-P992 — none of it is re-argued here, because none of it changed
in this move. What is NEW in this module is only :func:`run_sweep`: the bound,
unattended entry point the beat calls, and the terminal truth it returns.

CAL-P1019 / #2722 — THE SWEEP NOW READS THE VENUE'S STATUS, NOT ONLY ITS DATES.
Every candidate's event is already fetched with its nested markets, and every
leg of that payload carries the venue's own ``status``. It was being discarded.
That is the only signal that reaches the 20% of the settled cohort Kalshi
finalises EARLY — measured at the venue 2026-09-02, 10 of 49 sampled settled
markets still hold a FUTURE ``close_time``, so no date field and no date
predicate can ever select them, and the row goes on claiming to be open. The
write is at :data:`UPDATE_SQL`: ``status`` and ``settled_at``, on the venue's
word only, and never a grade (#1852's line is unchanged).

#2722, THE REACH HALF. That write only sees rows a selection hands it, and an
early final changes nothing in our row that a selection could key on.
:func:`run_settled_feed` keys on the venue instead: it walks Kalshi's own
settlement clock and hands over every ``open`` row whose event the venue
settled, whatever its date, ticker shape or place in the sweep's cursor.

#2722, THE ARCHIVE HALF. Neither of those can see a market Kalshi has moved to
``/historical/*``: the live listing no longer names it and ``get_event`` omits
its legs. :func:`read_archived_event_legs` reads that one exact event from the
archive when the live read returns the event with no legs, and
:func:`run_archive_settlements` walks every open row by id to reach them. The
walk is INACTIVE until a reviewed activation: the beat does not turn it on.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import text

# `KalshiAPIService` — NOT `KalshiAPIClient`, which has never existed in
# `app.services.kalshi_api`. CERT-766 caught the wrong name as an ImportError
# raised before argparse ran, so the script could not select a row, let alone
# write one, and the catch-up this whole ship depends on was a no-op.
from app.services.kalshi_api import KalshiAPIService, KalshiArchiveResponseMalformed
from app.utils.event_awards import CEREMONIES, ceremony_still_ahead
from app.utils.kalshi_fabricated_loss import RETRACTION_SOURCE
from app.utils.kalshi_resolution_window import (
    VENUE_SETTLED_STATUSES,
    derive_resolution_window,
    derive_venue_settlement,
    derive_venue_void,
    venue_backstop,
)
from app.utils.kalshi_retention import PROVABLY_PURGED_AGE_DAYS

# The band's calendar. Reused rather than restated: this is the SAME Eastern
# reading the ticker parser uses, so the day the band asks for and the day the
# ticker names cannot drift apart into a second implementation.
from app.utils.market_identity import eastern_game_date

#: What ONE unattended beat run may touch.
#:
#: 500 is the limit every attended run of this repair has used (CAL-P989's
#: catch-up, CAL-P992's re-runs), so the beat inherits a batch size whose venue
#: cost and wall time are already observed rather than picking a fresh one on
#: the day it becomes unattended. At 500/day against the 6,302 rows eligible on
#: 2026-09-03 the population is reached in ~13 runs — and because the ordering
#: is `updated_at ASC` and every write refreshes that stamp, the sweep rotates
#: rather than re-reading the same head (the starvation CAL-P992 measured).
SWEEP_BATCH_LIMIT = 500

#: Concurrent venue reads. Matches the attended default; Kalshi's rate limit has
#: never been the binding constraint at this width and a beat is not the place
#: to find out where it is.
SWEEP_CONCURRENCY = 6

#: How far back the played-game band reaches, in days — #3284 / CAL-P1016.
#:
#: It is `PROVABLY_PURGED_AGE_DAYS`, READ and not retuned (the same discipline
#: #3257 kept on the sibling drain). The band exists to rank rows the venue can
#: still answer for, and beyond this age the venue answers for nothing, so a
#: wider band would only promote rows that cannot be written. It is deliberately
#: the same constant the purge floor already uses rather than a second number
#: that could drift away from it.
PAST_EVENT_BAND_DAYS = PROVABLY_PURGED_AGE_DAYS

#: How far back the EVENT-DRIVEN arm looks for finished games — #4655.
#:
#: Six hours, and the number is a re-check budget rather than a reach. A game's
#: legs are selected the moment our own event goes `completed` and stay selected
#: until the venue finalizes them and the write drops them out, so the window is
#: "how long do we keep asking", not "how far back do we sweep". Six hours
#: covers the measured gap on the specimen (our final 03:26:32Z, Kalshi's
#: settlement 03:28:38Z — two minutes) with three orders of magnitude of slack
#: for a venue that settles late, and it bounds the population: measured on
#: production 2026-09-10 05:35Z, 29 events / 603 open legs in six hours, against
#: the 12,244 rows the population sweep is walking at 500 a night.
RECENT_FINAL_WINDOW_HOURS = 6

#: How far back the LIVE arm's band reaches, in hours — #5024.
#:
#: Bounded for one reason only: a row stuck in `status='live'` long after its
#: game ended would otherwise sit in this selection forever, asking the venue
#: every 10 minutes about a game nobody is playing. 12 hours clears the longest
#: real live windows we carry (a Test-match day, a five-set match, a full esports
#: series) with slack, against a measured 2026-09-11 02:4xZ population whose
#: OLDEST live event had started 3h45m earlier. It is a leash on stale liveness,
#: not a claim about how long games last.
LIVE_EVENT_WINDOW_HOURS = 12

#: How long a LIVE event's leg may go untouched by the price poller before the
#: row is treated as one the venue has stopped serving — #5024, second reach.
#:
#: WHAT THIS SCREEN ASSERTS, AND WHY IT IS CAUSAL RATHER THAN CIRCUMSTANTIAL.
#: `FuturesOutcome.last_updated` is the unconditional TOUCH stamp — the model
#: says so out loud ("poller alive", as against `price_changed_at`'s "price
#: fresh") — so it advances on every price-writing poll whether or not the number
#: moved. Kalshi drops a finalized market from the scan the live poller reads, so
#: the stamp stops advancing the moment the venue stops trading it. A live game's
#: still-traded market is touched every beat; a decided one is not touched again,
#: ever. That is a fact about the VENUE's listing, not an inference from a price.
#:
#: 5 MINUTES AGAINST A MEASURED 2-MINUTE CADENCE. Production 2026-09-20 22:1xZ,
#: all 328 live open KX rows: 262 touched inside 3 minutes, then a tail — 16 in
#: [3,5), 20 in [5,10), 7 in [10,15), 12 in [15,30), 11 past 30. The healthy bulk
#: and the tail are separated by that gap, and 5 minutes is two missed beats of
#: slack so ordinary poll jitter cannot manufacture a candidate.
#:
#: THE TOUCH AGE IS THE TIME SINCE THE VENUE CLOSED THE MARKET, MEASURED. This
#: is the evidence that the screen reads the settlement rather than correlating
#: with it. 2026-09-20 22:34Z, the 16 oldest rows this screen takes that the
#: empty book does not, each asked at the venue by ticker and its `close_time`
#: read back::
#:
#:     ticker                          touch age   venue verdict   closed for
#:     KXNFL1HTEAMTOTAL-26SEP20SEAARI    20 min    all-terminal      20 min
#:     KXNFL1H-26SEP20SEAARI             19 min    all-terminal      20 min
#:     KXNFL1HSPREAD-26SEP20WASDAL       16 min    all-terminal      17 min
#:     KXNFL3QSPREAD-26SEP20JACDEN       13 min    all-terminal      14 min
#:
#: The two columns agree to the poll cadence on all ten all-terminal rows. The
#: six that were still open are the shape you would predict — markets that stay
#: open until the whistle and are simply quiet (4th-quarter BTTS, safety,
#: defensive touchdown) — and each costs exactly one venue question and no
#: write, because `derive_venue_settlement` still decides.
#:
#: MEASURED PRECISION — 54% AND 63% ON TWO INDEPENDENT SAMPLES, NOT THE
#: SUSPENDED ARM'S 87%, AND THE NUMBERS ARE STATED BECAUSE THEY ARE LOWER.
#: 24 selected rows at 22:19Z: 13 all-terminal. The 16 above at 22:34Z: 10. A
#: CONTROL of 8 rows touched inside the minute returned 0 all-terminal, so the
#: screen is doing real work rather than selecting a slate at random.
#:
#: WHY NOT REUSE THE SUSPENDED ARM'S FROZEN-BOOK PREDICATE, WHICH IS ALREADY
#: WRITTEN. Measured on this population rather than inherited: on live events it
#: selects 218 of 328 rows at 25% precision (24 asked at the venue, 6
#: all-terminal). Its 87% was measured on SUSPENDED rows, where the game is over
#: and every book is a relic; during play a wide book beside a moved probability
#: is what a live market NORMALLY looks like. Widening on it would spend four
#: reads in five on healthy markets. This screen takes 50 rows instead of 218 and
#: is right about twice as often.
#:
#: THE RESIDUAL, NAMED. The aggregate is per MARKET — a row is stale only when
#: NO leg has been touched — so one still-served leg keeps a part-settled market
#: fresh and out of this band. That is deliberate (`derive_venue_settlement`
#: refuses a part-settled event anyway, so selecting it would buy a read and no
#: write) but it does mean an event whose venue keeps quoting a dormant leg is
#: reached by the completed arm at the whistle, not by this one.
LIVE_STALE_TOUCH_MINUTES = 5

#: How far back the SUSPENDED arm's band reaches, in hours — #5596.
#:
#: 14 days, and the number is a leash rather than a claim. A `suspended` event
#: never reaches a terminal status on its own (#5881: 59 finished MLB games have
#: been frozen there since Sep 2), so unlike `completed_at` there is no clock
#: ticking that would retire a row from this band by itself — without a floor a
#: stuck event would be re-asked at the venue every 10 minutes forever. 14 days
#: covers the whole live population with slack: measured on production
#: 2026-09-14 05:17Z the OLDEST suspended open KX market commenced 2026-09-03
#: 18:50Z, ten days back.
SUSPENDED_EVENT_WINDOW_HOURS = 336

#: How far a leg's stored probability may sit from the midpoint of its OWN
#: two-sided book before the row is treated as frozen — #5596.
#:
#: This is the second freeze signature, and it is the complement of #5024's
#: empty book rather than a variation on it. When Kalshi finalizes a market the
#: book can be left behind in either of two states, and which one we keep is an
#: accident of when the last poll landed: BOTH sides gone (`yes_bid = 0 AND
#: yes_ask = 1`, #5024's screen), or the last live two-sided quote frozen in
#: place while `current_probability` has already run to the settlement tail. The
#: second is invisible to every existing screen precisely because it looks
#: healthy — a tight, plausible book.
#:
#: The row REFUTES ITSELF, so no ground truth is needed to select it: market
#: 60790861 leg `KXEPLSCORE-26SEP12SUNARS-SUN0ARS2` served `current_probability`
#: 0.99 against its own `0.1300 / 0.1400` book, whose midpoint agrees with both
#: `opening_probability` 0.135 and `current_american_odds` +641. One of those two
#: numbers is a lie and the row says so unaided.
#:
#: AND THE LIE IS THE BOOK, NOT THE 0.99 — worth stating, because the obvious
#: reading of "99% against a 13% book" is that the 99% must be withdrawn. Asked at
#: the venue, that leg (`Arsenal wins 2-0`) settled **`result='yes'`**, and #5596's
#: own headline specimen settled the same way (`KXJLEAGUEGAME-26SEP12MACMAR-TIE`,
#: `result='yes'` — the J-League match really did end a draw). The probability had
#: converged on the truth; the two-sided quote beside it is the relic, frozen by
#: the last poll before close. So this arm exists to stop the pair being presented
#: as a LIVE price, not to suppress the number — which is also why it is safe for
#: the write to leave every price exactly where it is.
#:
#: 0.10 measured, not chosen: over the 30 sampled suspended markets carrying this
#: signature on 2026-09-14 05:16Z, 26 (87%) were `finalized` at the venue. It is a
#: SCREEN, NOT A VERDICT — `derive_venue_settlement` still decides, and the other
#: 4 cost one question and no write (`UPDATE_SQL`'s `ELSE status`).
FROZEN_BOOK_GAP = 0.10

#: What ONE run of the event-driven arm may touch.
#:
#: 200 against a measured 603-leg six-hour population, ordered freshest-final
#: first, so the newest finished game is always inside the first batch — which
#: is the only ordering that can meet #4655's bar (a finished game's tickers
#: reached within 30 minutes of the venue settling). It is deliberately NOT
#: sized to drain the window in one run: the arm runs every 10 minutes, so the
#: window drains at 1,200 legs/hour against a population that refills at the
#: rate games finish.
RECENT_FINAL_BATCH_LIMIT = 200

#: What ONE run of the ALREADY-RESOLVED void arm may ask the venue — #7035,
#: CERT-3324's required repair.
#:
#: 🔴 WHY THIS ARM HAD TO EXIST AT ALL, and the reason is a reachability failure
#: rather than a tuning one. Both selections above open with `fm.status = 'open'`
#: — that screen IS the drain, and it is right for them. But the fixture #7035
#: was filed for is already `resolved`: measured on production 2026-09-23 04:2xZ,
#: all four Levante–Bilbao legs (60481773, 60636796, 60636798, 60636800) read
#: `status='resolved'` with `settled_at` set, on an event still `suspended`, with
#: `venue_voided` NULL. The sweep marked them over and never recorded WHY, so the
#: page has nothing to say but "No result reported". No batch size reaches them:
#: the capture ran on a population its own selection excluded.
#:
#: 60 AGAINST A MEASURED 489. Production, same minute, the exact predicate below:
#: 489 rows over 324 events in the 14-day band, 0 of them legless. At 60 a run
#: and a 10-minute beat the standing population is drained inside two hours, and
#: it does not refill at that rate — a postponement is rare against the rate
#: games finish. It is deliberately small: this arm rides #4655's beat and must
#: never be the reason that beat misses its 30-minute bar.
RESOLVED_VOID_BATCH_LIMIT = 60

#: The already-resolved void selection — #7035.
#:
#: FOUR SCREENS, AND EACH ONE IS A MEASUREMENT RATHER THAN A GUESS.
#:
#: 1. `e.status = 'suspended'` is what separates a postponed fixture from a
#:    played one, and it is the screen that REFUSES THE PLAYED CONTROL the cert
#:    asked for. Same minute, same band: `completed` events hold 11,512 resolved
#:    rows with a graded leg and **2,843 with none** — that second bucket is
#:    "played, we simply have not graded it yet", it is identical to this arm's
#:    population on every other axis, and stamping one of them `venue_voided`
#:    would put "no result was ever reported" on a game that WAS played. The
#:    event status is the only thing that tells them apart before the venue is
#:    asked, so it is a screen and not an ordering.
#: 2. The ungraded test, `NOT EXISTS (... is_winner IS TRUE)`: a row we have
#:    already graded had its result reported, so there is nothing to capture.
#: 3. The legs test, `EXISTS (...)`: without it a row with NO outcomes satisfies
#:    the ungraded test vacuously, and "we never priced this" is not "nobody
#:    reported a result" (#5024's own note, one screen up, for the same reason).
#:    Measured 0 such rows today; it is here because 0 is a reading, not a law.
#: 4. THE IDEMPOTENCY SCREEN, and it is load-bearing rather than hygiene. 🔴 A
#:    14-ticker venue sample of this exact population answered **4 voided / 10
#:    graded** — so 71% of the selection is a row the venue WILL name a result
#:    for, which this arm must refuse and must then never ask about again. With
#:    no stamp those ~350 rows would be re-read every 10 minutes for 14 days.
#:    That is precisely the jam CAL-P998 measured one screen below: a row that
#:    gets no write never rotates, and 500 of them are enough to wedge a beat.
#:    So a terminal answer is RECORDED either way — `venue_voided` when the venue
#:    declined to grade, `venue_void_checked_at` when it did grade — and both
#:    spellings drop the row out of this selection permanently. A NON-terminal
#:    answer is stamped with neither, so a market the venue has not finished is
#:    re-asked, which is the one case that must stay open.
#:
#: The band is `SUSPENDED_EVENT_WINDOW_HOURS`, READ and not retuned — the same
#: 14 days the suspended arm above already reaches over the same population,
#: rather than a second number that could drift away from it.
#:
#: Ordered oldest-commence first: a postponement that has sat unexplained the
#: longest is the one a reader has been staring at the longest.
RESOLVED_VOID_SELECT_SQL = """
    SELECT fm.id, fm.external_id, fm.resolution_date, fm.commence_time,
           fm.market_tier
    FROM futures_markets fm
    JOIN events e ON e.id = fm.event_id
    WHERE fm.source = 'kalshi'
      AND fm.status = 'resolved'
      AND fm.external_id LIKE 'KX%'
      AND fm.market_metadata->>'venue_voided' IS NULL
      AND fm.market_metadata->>'venue_void_checked_at' IS NULL
      AND e.status = 'suspended'
      AND e.commence_time IS NOT NULL
      AND e.commence_time >= :suspended_floor
      AND EXISTS (
            SELECT 1 FROM futures_outcomes fo WHERE fo.market_id = fm.id
      )
      AND NOT EXISTS (
            SELECT 1
              FROM futures_outcomes fo
             WHERE fo.market_id = fm.id
               AND fo.is_winner IS TRUE
      )
    ORDER BY e.commence_time ASC, fm.id ASC
    LIMIT :limit
"""

#: The event-driven selection — #4655.
#:
#: WHY THIS EXISTS BESIDE `SELECT_SQL` RATHER THAN REPLACING IT. The population
#: sweep asks "which rows have I not looked at recently"; this asks "which game
#: just finished". They are different questions and the second one cannot be
#: expressed as an ordering of the first: `updated_at ASC` puts the freshest
#: final LAST, because a game that just finished was being polled until minutes
#: ago and therefore carries the NEWEST stamp in the population. The opener's 61
#: legs were frozen at `updated_at = 00:51:04Z` — newer than thousands of rows
#: ahead of them in the sweep's queue — so no batch size of the population sweep
#: reaches a fresh final in time. That is the whole defect (#4655): both existing
#: arms are population sweeps, and neither is keyed on the event.
#:
#: THE KEY IS OUR OWN EVENT, not a ticker date. `events.completed_at` is the
#: instant an authority told us the game was over, and the legs are already tied
#: to it by `futures_markets.event_id` — verified on the specimen before this was
#: built: all 61 of the opener's legs carry `event_id = 14780138`, whose
#: `completed_at` is 2026-09-10 03:26:32Z. A ticker-date band cannot do this job
#: (it resolves to a DAY, and a Sunday slate finishes across six hours), and
#: `commence_time` cannot either — #2771's 4,954 sealed rows carry the poisoned
#: future backstop there.
#:
#: `status = 'open'` IS THE DRAIN. A leg the venue confirms settled is written to
#: `'resolved'` by `UPDATE_SQL`, so it leaves this select permanently on the run
#: that fixes it. The window therefore self-drains and re-asking is free: a leg
#: still selected an hour after its game ended is a leg the venue has not
#: finalized yet, which is exactly the row we want to keep asking about.
#:
#: `LIKE 'KX%'` is kept here although `SELECT_SQL` dropped it (#2773): this arm
#: selects game families linked to an event, and those are all `KX` tickers.
#:
#: THE LIVE ARM — #5024, and the reason `e.status = 'completed'` alone was not
#: enough. Kalshi markets `can_close_early`: "This market will close and expire
#: early if the event occurs." So a question can be DECIDED an hour before the
#: whistle, and keying settlement on our own `completed_at` cannot reach it —
#: not late, but not at all until the game ends.
#:
#: THE DATED SPECIMEN (standing notice 26/27), live SF@LAR 2026-09-11: Kyren
#: Williams scored at 01:20Z; Kalshi closed his leg at 01:20:26Z and finalized it
#: `result='yes'` with `settlement_ts=01:22:33Z`, and finalized the 25 losing
#: legs by 01:45Z. At 02:32Z — 70 minutes later, mid-second-quarter — our row was
#: still `status='open'` and the page drew an open 26-rung ladder summing to
#: 124%, Kyren Williams at 99% and Brock Purdy still listed at 1% to score a
#: touchdown someone else had already scored. Measured over all 48 live-event
#: rows carrying the empty-book signature that minute: 38 were ALL-terminal at
#: the venue, 3 more were terminal-past-dormant-legs, 6 genuinely part-settled
#: and 1 genuinely open — so 41 of 48 were decided and unreachable.
#:
#: WHY THE `EXISTS` AND NOT SIMPLY `e.status = 'live'`. A live game's every leg
#: is a candidate, so the bare predicate would put ~97 rows per NFL night — and
#: on a Sunday slate several hundred — through a venue read every 10 minutes,
#: most of them markets that are still trading normally. `yes_bid = 0 AND
#: yes_ask = 1` is the EMPTY BOOK: both sides gone, which is what a venue leaves
#: behind when it stops trading a market. It is the same signature the reader
#: can see as a stuck 99%/1% ladder when the stored number comes from the last
#: trade. The shared price rule only accepts a trade the latest book supports.
#: Measured precision on the 48 above: 41/48.
#: It is a screen, not a verdict — the venue read still decides, and a market
#: whose book is merely thin costs one question and no write.
#:
#: FINALS STILL WIN THE BATCH. `completed_at DESC NULLS LAST` sorts every
#: finished game ahead of every live one, so the live arm can only ever consume
#: batch capacity a final did not want. #4655's 30-minute bar is unchanged.
#:
#: THE SUSPENDED ARM — #5596, and the reason the two arms above reach NONE of it.
#: Both are keyed on our own event reaching a terminal-ish status, and a
#: `suspended` event never does. Measured over #5596's whole Kalshi population on
#: 2026-09-14 05:16Z — 51 markets / 114 legs, every one of them `finalized` at the
#: venue (114/114, asked by ticker) — the linked events read `suspended` (44) or
#: `scheduled` (7), `completed_at` NULL on all 51. Run against those ids the
#: completed arm selects 0, the live arm selects 0, and PR #5913's pre-kick-off
#: scope selects 0. Not late: unreachable.
#:
#: WHAT THE READER SEES WITHOUT IT. `Machida Z vs Marinos`, a J-League game that
#: had already been played: `Tie` served at **99%** with both teams at **1%**,
#: over a coherent book naming Marinos the ~70% favourite — three numbers summing
#: to 101% on a page presenting a finished match as live (#5596, filed by ux/1213).
#:
#: WHY `suspended` AND NOT ALSO `scheduled` OR THE UNLINKED ROWS. Precision,
#: measured the same minute by asking Kalshi about 30 markets per bucket carrying
#: the frozen signature: `suspended` **26/30 finalized (87%)**, `scheduled` 7/28
#: (25%), and markets with NO linked event **1/26 (4%)** — 485 of them, nearly all
#: genuinely trading. Widening past `suspended` would spend a venue read every 10
#: minutes, forever, on markets that are perfectly healthy, because a row that is
#: never settled never leaves the selection. The unlinked rows are a real gap
#: (`JOIN events` cannot see them at all) and they are NOT this ship.
#:
#: FINALS STILL WIN, unchanged: a suspended event has `completed_at` NULL, so
#: `NULLS LAST` keeps every one of these behind every genuine final.
#:
#: THE SUSPENDED ARM'S THIRD SCREEN: A SIBLING THE VENUE HAS GRADED (#8807).
#: Both book screens above depend on a price poll landing AFTER the venue
#: finalizes the market, because that later poll is what leaves the empty or
#: frozen book behind. If the poller last touched the book while the market was
#: still trading, the stored quote stays tight and matches its own probability,
#: and neither screen can ever see it.
#:
#: THE DATED SPECIMEN, Vacherot–Harris (event 15318588, `suspended`), Sat
#: 2026-09-26. Kalshi finalized `KXATPEXACTMATCH-26SEP25VACHAR` at 10:40:37Z,
#: HAR20 `yes`. Our legs were last touched at 09:35:32Z, mid-match, with a
#: 0.57/0.61 book beside 0.59. At 13:05Z the row was still `open`, and the page
#: read "Settled · Harris wins" over live-looking exact-score prices. The same
#: event's match-winner row had been graded `api_settlement` at 12:54Z.
#:
#: Measured on production 2026-09-26 13:06Z with exactly this clause: **21 open
#: rows on 9 suspended events**. Only 2 of them carried a book signature. Asked
#: at Kalshi by event ticker, **10 of 11 were `finalized`**: VACHAR exact score,
#: game total and game spread, CINMUL exact score, NPB HANYOK game and total,
#: ITF PAWHAT, and three esports map totals. The one still `active` was Laver
#: Cup ALCFRI, whose resolved "sibling" is a doubles match linked to the same
#: event. It costs one question and no write (`UPDATE_SQL`'s `ELSE status`).
#: The whole statement run on production at 13:10Z with the binds `run_recent_finals`
#: supplies: 11 rows before this screen, 33 after. Every added row is on a
#: suspended event, and none of the 11 dropped out.
#:
#: The sibling must carry the VENUE'S OWN grade (`api_settlement` on a winning
#: leg). A row we resolved by inference is not evidence that the venue is done
#: with the event. Being on the same event is not a verdict either: a set-one
#: winner is graded while the match is still being played. So this screen only
#: decides whom to ASK, and `derive_venue_settlement` decides the write. The
#: population is the 21 above, so the cost is a couple of dozen extra venue
#: reads per 10-minute run.
RECENT_FINAL_SELECT_SQL = """
    SELECT fm.id, fm.external_id, fm.resolution_date, fm.commence_time,
           fm.market_tier
    FROM futures_markets fm
    JOIN events e ON e.id = fm.event_id
    WHERE fm.source = 'kalshi'
      AND fm.status = 'open'
      AND fm.external_id LIKE 'KX%'
      AND (
            (
              e.status = 'completed'
              AND e.completed_at IS NOT NULL
              AND e.completed_at >= :final_floor
            )
         OR (
              e.status = 'live'
              AND e.commence_time IS NOT NULL
              AND e.commence_time >= :live_floor
              AND (
                    EXISTS (
                          SELECT 1
                            FROM futures_outcomes fo
                           WHERE fo.market_id = fm.id
                             AND fo.current_yes_bid = 0
                             AND fo.current_yes_ask = 1
                    )
                    -- #5024's second reach: the venue has stopped serving this
                    -- market to the price poller. See LIVE_STALE_TOUCH_MINUTES.
                    -- The EXISTS guard is not ceremony — without it a row with
                    -- no legs at all satisfies the NOT EXISTS vacuously, and
                    -- "we have never priced this" is not "the venue dropped it".
                 OR (
                      EXISTS (
                            SELECT 1
                              FROM futures_outcomes fo
                             WHERE fo.market_id = fm.id
                      )
                      AND NOT EXISTS (
                            SELECT 1
                              FROM futures_outcomes fo
                             WHERE fo.market_id = fm.id
                               AND fo.last_updated >= :stale_touch_floor
                      )
                    )
              )
            )
         OR (
              e.status = 'suspended'
              AND e.commence_time IS NOT NULL
              AND e.commence_time >= :suspended_floor
              AND (
                    EXISTS (
                          SELECT 1
                            FROM futures_outcomes fo
                           WHERE fo.market_id = fm.id
                             AND (
                                   -- #5024's signature: both sides gone.
                                   (fo.current_yes_bid = 0 AND fo.current_yes_ask = 1)
                                   -- #5596's: a tight two-sided book frozen beside a
                                   -- probability that has already run to the tail.
                                   -- The row refutes itself; see FROZEN_BOOK_GAP.
                                OR (
                                     fo.current_yes_bid > 0
                                     AND fo.current_yes_ask < 1
                                     AND fo.current_probability IS NOT NULL
                                     AND ABS(
                                           fo.current_probability
                                           - (fo.current_yes_bid + fo.current_yes_ask) / 2
                                         ) > CAST(:frozen_gap AS numeric)
                                   )
                                 )
                    )
                    -- #8807's: the venue has already GRADED another question on
                    -- this same event. The book can be healthy-looking forever
                    -- once the poller stops touching it. See the note above.
                 OR EXISTS (
                          SELECT 1
                            FROM futures_markets sib
                            JOIN futures_outcomes sfo ON sfo.market_id = sib.id
                           WHERE sib.event_id = fm.event_id
                             AND sib.source = 'kalshi'
                             AND sib.status = 'resolved'
                             AND sfo.is_winner IS TRUE
                             AND sfo.resolution_source IN ('api_settlement')
                    )
              )
            )
      )
    ORDER BY e.completed_at DESC NULLS LAST, e.commence_time DESC, fm.updated_at ASC
    LIMIT :limit
"""


def default_session_maker():
    """The session factory both entry points fall back to when none is injected.

    #4699 — THIS MUST BE LOOP-SCOPED, AND IT USED TO BE THE APP'S GLOBAL ENGINE.

    Both entry points are driven by `_tracked_run` -> `run_async` ->
    `asyncio.run(coro)`, which builds a fresh event loop per invocation and
    CLOSES it on return. The module-level `async_session_maker` keeps its pool
    across invocations, so on the second run its pooled connections are bound to
    the first run's dead loop; `pool_pre_ping=True` then pings one on the new
    loop and raises `RuntimeError`.

    Measured on production the night #4655 shipped: `settle_kalshi_recent_finals`
    succeeded on the 07:10Z run — the first after v4395 cycled the dynos, when
    the global pool was empty — and then failed on 07:20Z (80 ms) and 07:30Z
    (8 ms), 0 successes against 3 starts. `app/tasks/base.py` says exactly this
    in `_get_task_engine`'s docstring: it exists for "avoiding the 'attached to a
    different loop' errors when reusing the module-level engine across Celery
    task invocations". The new arm simply did not use it.

    `get_task_session` builds an engine bound to the current loop and disposes
    it in a `finally`. It is called in three bounded places per run — the two
    reads and the one batched write — never per market, so an engine per call is
    cheap at this cadence.

    ONE function rather than the same fallback expression at each call site: the
    two entry points had identical defaults and only one of them was reachable
    often enough to reveal the bug.
    """
    from app.tasks.base import get_task_session

    return get_task_session


@dataclass
class _Leg:
    close_time: Optional[datetime]
    expiration_time: Optional[datetime]
    # #2644 (CAL-P1127). This sweep is the SECOND writer of `resolution_date` —
    # the poller is the first — and both derive it through
    # `derive_resolution_window`. Teaching only the poller would leave the two
    # writers applying different rules to the same column.
    #
    # Stated precisely, because the failure is narrower than "it would revert
    # the fix": the row selector (`resolution_date IS NULL OR resolution_date >=
    # expiration_time`) stops selecting a row once #2644 has pulled its date
    # below the backstop, so a corrected row is not re-stamped. What an untaught
    # sweep WOULD do is stamp the pad on the rows it does still reach — a row
    # with a NULL `resolution_date`, or one the poller has not re-polled since
    # this shipped — leaving them on 2029 until the poller happens to touch
    # them. The write is unconditional (`moved_earlier` is a counter, not a
    # guard), so that is a real write of a known-wrong date, not a no-op.
    #
    # Defaulted so no other construction site has to change.
    expected_expiration_time: Optional[datetime] = None


def _parse(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


#: A row is a candidate while the date we hold for it is still PROVISIONAL, i.e.
#: while the venue has not yet told us when trading actually stopped.
#:
#: `expiration_time IS NULL` alone — the original marker — is "have I ever touched
#: this row", and CAL-P992 measured what that costs. Kalshi sets `close_time` equal
#: to the backstop while a market is ACTIVE and rewrites it to the settlement
#: instant on finalize. So a row swept while its market was still trading is written
#: with `resolution_date == expiration_time`, which stamps the backstop column and
#: makes the row permanently unselectable — and then the market finalizes and the
#: open-market poll can never re-enumerate it (gotcha #33). The row keeps a future
#: date forever and no run of this script can reach it. Measured on production
#: 2026-09-02: 5,143 `status='open'` rows already sealed this way, five of them
#: (US Open `KXWTASETWINNER` / `KXATPEXACTMATCH` legs) finalized at the venue within
#: an hour of the sweep that sealed them.
#:
#: `resolution_date >= expiration_time` is the provisional test and it is a
#: PROVENANCE read, not a proxy: it is true exactly while `resolution_date` is still
#: a backstop. Once the venue rewrites `close_time`, `resolution_date` moves strictly
#: earlier, the row converges out, and it stays out — the same convergence the old
#: marker gave, keyed on the fact that makes the row done rather than on the fact
#: that we looked at it.
#:
#: NO TICKER PREFIX — #2773. This used to read `external_id LIKE 'KX%'`, which shut
#: out every legacy-ticker row on the stated grounds that all of them were
#: genuinely-future 2027-2032 political/macro markets. That expired: the
#: `SENATE*-26` / `HOUSE*-26` / `GOVPARTY*-26` families are the November 2026
#: midterms, stored on Kalshi's one-year backstop, so a tier-1 page printed
#: "Maine Senate winner? — Resolves Nov 3, 2027" five weeks before election day.
#: Venue-read 2026-09-26 of all 209 open legacy rows through this module's own
#: derivation: 124 move EARLIER onto `expected_expiration_time` (every one still in
#: the future, earliest 2027-01-04), 85 unchanged, 0 later, 0 past-dated, 0
#: settled — so the pad-only `min()` cannot resolve any of them early (#8586).
#: The venue read is by event ticker whatever its prefix, and nothing downstream of
#: the SELECT parses `KX`. `external_id IS NOT NULL` is the one screen the prefix
#: was also doing: a row with no ticker has nothing to ask the venue.
#: The two sibling selects (`RESOLVED_VOID_SELECT_SQL`, `RECENT_FINAL_SELECT_SQL`)
#: keep their prefix — they select played games, which are all `KX` tickers.
#:
#: ORDERING — `updated_at ASC`, NOT `market_tier ASC`. Tier-first is what the
#: original backlog wanted, but on the provisional population it starves: measured
#: 2026-09-02, tier 1+2 hold 2,951 provisional rows and tier 5 holds 2,038, so a
#: `--limit 500` run ordered by tier never reaches tier 5 at all — and tier 5 is
#: where the settled prop legs live. `updated_at ASC` is not a tie-break dressed up:
#: on a `status='open'` Kalshi row the 2h poller bumps `updated_at` only while the
#: venue still enumerates the market as open, so the moment Kalshi finalizes it the
#: stamp FREEZES (gotcha #33 read forwards). Least-recently-enumerated first is
#: therefore a direct observation of "most likely already settled", and it rotates,
#: so no row can be starved behind a prefix. `commence_time` cannot do this job:
#: 4,954 of the 5,143 sealed rows carry `commence_time = expiration_time`, the same
#: poisoned backstop, so a "has it commenced" gate would have missed all five of the
#: rows that motivated this change.
SELECT_SQL = """
    SELECT id, external_id, resolution_date, commence_time, market_tier
    FROM futures_markets
    WHERE source = 'kalshi'
      AND status = 'open'
      AND external_id IS NOT NULL
      AND (expiration_time IS NULL
           OR resolution_date IS NULL
           OR resolution_date >= expiration_time)
      AND (commence_time IS NULL OR commence_time >= :purge_floor)
    ORDER BY updated_at ASC NULLS FIRST,
             market_tier ASC NULLS LAST,
             commence_time DESC NULLS LAST
    LIMIT :limit OFFSET :offset
"""

# ---------------------------------------------------------------------------
# The played-game band — #3284 / CAL-P1016
# ---------------------------------------------------------------------------
#
# WHAT THE BEAT'S FIRST UNATTENDED RUN MEASURED (2026-09-05 04:20Z, production,
# `task-metrics?task=kalshi_resolution_window`): 500 candidates, 125 written,
# 121 of those `unchanged` because the venue still reports the backstop, and
# **`newly_past = 4`**. Five hundred venue reads bought four corrected dead
# prices. At a 500-row batch against ~7,000 eligible rows the cycle is ~14
# nights, so a market that finalises just after its slot keeps a live-looking
# price and a fabricated future date for up to a fortnight. That is #2660's card
# ("a golf round that settled five days ago") as a standing mechanism.
#
# WHY `updated_at ASC` ALONE CANNOT FIND THEM. CAL-P992 chose that ordering on
# the argument that the 2h open-market poll bumps `updated_at` only while the
# venue still lists a market, so a frozen stamp detects finalisation. Measured
# 2026-09-05: of 8,879 `status='open'` KX rows only 237 were touched in the last
# 3 hours and 1,428 in the last 26 — the poller's COVERAGE, not the venue's
# listing, dominates the stamp. Four rows sampled from the stale band and
# checked against Kalshi's own API were two genuinely active (2027 midterms,
# Hannover mayor) and two finalised days ago. The stamp does not separate them.
#
# THE SIGNAL THAT DOES is already in the row and gotcha #14 already prefers it
# over `commence_time`: the ticker's own `YYMONDD` segment
# (`app/utils/market_identity.py:ticker_game_date`). `commence_time` cannot do
# this job — 4,954 of the 5,143 sealed rows carry `commence_time` equal to the
# same poisoned backstop (#2771).
#
# MEASURED YIELD, at the venue (12 rows sampled from the band, Kalshi public
# API, 2026-09-05): **8 finalised with a `close_time` months earlier than the
# date we store** — they converge on read — 3 purged/no markets (#2723's
# stranded cohort), 1 genuinely active. ~67% against the beat's measured 0.8%.
#
# IT IS AN ORDER, NEVER A PREDICATE, and the 12th sample is why: `KXMYSLGAME-
# 26SEP04BRUJOH` is a season market whose ticker date is its opener, so a FILTER
# on the band would wrongly promote-and-exclude it while a SORT merely
# mis-orders it. :func:`banded_select_sql` therefore reuses `SELECT_SQL`'s own
# text and rewrites only its ORDER BY — `test_the_band_changes_only_the_order`
# proves the predicate is byte-identical rather than asserting it in prose.
#
# PORTABLE ON PURPOSE. The band is a bounded list of literal day tokens built in
# Python, matched with plain `LIKE`, because the guards for this SQL execute it
# against SQLite and Postgres has no shared regex/`strpos` spelling with it. The
# bound is what makes the list finite: only days the venue can still answer for
# are worth ranking, so the token list is at most `PAST_EVENT_BAND_DAYS` long.

_BAND_MONTHS = (
    "JAN",
    "FEB",
    "MAR",
    "APR",
    "MAY",
    "JUN",
    "JUL",
    "AUG",
    "SEP",
    "OCT",
    "NOV",
    "DEC",
)


def past_event_band_tokens(
    now: datetime, *, days: int = PAST_EVENT_BAND_DAYS
) -> list[str]:
    """`LIKE` patterns for every ticker day-stamp whose game has been played.

    Strictly BEFORE today and no older than ``days``. Strictly-before matches
    the measured cohort (604 rows on 2026-09-05) and keeps a game that is being
    played right now out of the band, where it would only spend a venue read to
    be told the backstop again.

    TODAY IS THE VENUE'S DAY, NOT UTC's — #3293 / CAL-P1017, CERT-1939's named
    follow-up, and it is not cosmetic. The ticker's ``YYMONDD`` is a US Eastern
    trading day
    (:func:`app.utils.market_identity.ticker_game_date`), while the beat fires at
    04:20Z. Under EDT that instant is 00:20 ET on the SAME calendar day and the
    two readings agree, which is why the 2026-09-05 measurement could not see
    this. Under EST it is 23:20 ET on the day BEFORE, so a UTC reading of
    "strictly before today" admits the Eastern day still in progress. Measured on
    production 2026-09-05, that day is the *largest* cohort in the whole band —
    785 eligible rows on `26SEP05` against 212 on the finished `26SEP04` — so at
    rank 0 it would fill the entire 500-row batch with games that have not
    finished, and the batch would never reach a played day at all. The band
    would invert into the starvation it was built to end, on 2026-11-01, with no
    code change to blame.

    ``purge_floor`` deliberately stays on the UTC clock: it is an age in absolute
    time, not a position in the venue's calendar.

    Newest first, so the caller can also read the list as the order in which the
    band's days became answerable.
    """
    today = eastern_game_date(now)
    if today is None:
        raise TypeError(
            "past_event_band_tokens needs a datetime to read the venue's day; "
            f"got {type(now).__name__}"
        )
    tokens: list[str] = []
    for back in range(1, max(0, int(days)) + 1):
        d = today - timedelta(days=back)
        tokens.append(f"%-{d.year % 100:02d}{_BAND_MONTHS[d.month - 1]}{d.day:02d}%")
    return tokens


def band_bind_params(tokens: list[str]) -> dict:
    """``{'band_0': '%-26SEP04%', ...}`` — one bind per token, never interpolated.

    The tokens are machine-built from a clock and could not carry an injection
    today, but a SQL string that concatenates values is a habit that outlives
    the day its inputs were safe.
    """
    return {f"band_{i}": tok for i, tok in enumerate(tokens)}


def band_rank_sql(n_tokens: int) -> str:
    """The leading sort key: DAYS SINCE THE GAME, and ``n_tokens`` for the rest.

    Graded rather than binary, and the grading is not a refinement — it is what
    makes the band's head answerable. Measured on production 2026-09-05: under a
    binary rank the band's first 14 rows probed at the venue as 4 convergeable,
    3 still active and **7 purged**, because the inherited `updated_at ASC`
    tie-break sorts the oldest — hence deadest — stamps to the front of the
    band. A random sample from the same band was 8 convergeable of 12. The
    difference is entirely the within-band order.

    :func:`past_event_band_tokens` yields newest-first, so the token's own index
    IS its age in days and one `CASE` expresses both facts. Non-band rows take
    ``n_tokens`` — strictly larger than every band rank, so they follow the
    whole band and their inherited ordering is untouched among themselves.

    ``n_tokens == 0`` yields ``NULL``, not ``0``: an empty band must leave the
    inherited ordering exactly as it was, a `CASE` with no arms is not valid
    SQL, and a bare integer in an ORDER BY is an ORDINAL COLUMN REFERENCE in
    both SQLite and Postgres — `ORDER BY 0` is "term out of range", which is how
    the zero case would have failed in production rather than in a guard.
    """
    if n_tokens <= 0:
        return "NULL"
    arms = " ".join(
        f"WHEN external_id LIKE :band_{i} THEN {i}" for i in range(n_tokens)
    )
    return f"CASE {arms} ELSE {n_tokens} END"


# ---------------------------------------------------------------------------
# The fully-retracted band — #7000
# ---------------------------------------------------------------------------
#
# A SECOND ORDER TERM, ranked BELOW the played-game band and above everything
# else, for the one cohort in this population that NO grading band can ever ask
# about. A market whose every leg carries `ungradeable_result` is invisible to
# all three bands in `backfill_winners`: band 1 excludes retracted legs by name
# ("it is a decision, not a gap"), band 2 requires `status = 'resolved'`, and
# band 3 requires at least one leg carrying an AUTHORITATIVE source — which this
# cohort, by definition, has none of. So if the venue has finalised it, nothing
# in the product will ever find out. This sweep is the only rail that can, and
# until now it ranked them by the inherited `updated_at ASC`, i.e. by the
# poller's coverage.
#
# WHY THE RETRACTION IS EVIDENCE AND NOT NOISE. `repair_kalshi_fabricated_loss`
# writes `ungradeable_result` over a leg that was carrying `api_settlement` and
# nothing else ("Every target leg carries ``api_settlement`` and is a loss"), so
# a retracted leg is a FORMER venue grade: we read a settlement for that exact
# ticker once. The retraction says the venue's `result` was `scalar`/empty at
# that moment, and `resolution_authority` calls it "reversible by evidence and
# by nothing else" — but no rail ever goes back for the evidence. This order
# term is that visit.
#
# MEASURED ON PRODUCTION 2026-09-18 20:45-21:05Z. The cohort is **3,464 open
# families** (4,696 including already-resolved ones), 2,902 of them tier 1-3.
# Probed at Kalshi itself (notice 26/27), 25 tickers drawn pseudo-randomly
# across staleness bands: **3 finalised with a full set of per-leg results**
# (`KXEMMYCOUNT-26WID` 19/19, `KXVOTEPRIMARY-CTPRIMARY01D26LBRO` 9/9,
# `KXPRIMARYMOV-CTPRIMARY01D26` 9/9), the rest genuinely `active` — 2027 NFL and
# NCAAF seeding, December hurricanes, midterms. So the cohort's yield is ~12%,
# against **the beat's own measured base-order yield of 0.8%** (4 `newly_past`
# from 500 reads, 2026-09-05). Fifteen times the corrections per venue read, on
# a budget that is already being spent.
#
# IT RANKS SECOND, NOT FIRST, AND THAT IS THE MEASUREMENT TALKING: the
# played-game band probed at ~67% and this one at ~12%, so promoting this above
# it would spend the batch's head on the weaker signal. Non-cohort rows keep
# their inherited order among themselves exactly as before.
#
# A STALENESS GATE WAS TRIED AND REJECTED, because the rejection is the useful
# part. "Every leg retracted AND not price-polled for a day" looks like "it has
# left the venue's open listing" (gotcha #33), and the split is even cleanly
# bimodal — 1,747 rows unseen for >12h against 1,135 seen inside 6h, with
# nothing in between. It is still wrong: the head of that stale cohort probed as
# `KXSWEDENPARLI-26`, `KXHOUSERACE-DCAL-26` and eight 2027 `KXNFLSEED` tickers,
# every one of them `active` at the venue. This module already says why in its
# own words — "the poller's COVERAGE, not the venue's listing, dominates the
# stamp" — and the measurement reproduced it. Membership is therefore the
# retraction ALONE; no date, no stamp.
#
# SQLite-compatible on purpose, like the band above: the guards execute this SQL
# against SQLite, so this is a correlated `EXISTS` pair and nothing cleverer.
RETRACTED_COHORT_RANK_SQL = f"""CASE WHEN EXISTS (
                     SELECT 1 FROM futures_outcomes fo
                      WHERE fo.market_id = futures_markets.id
                        AND COALESCE(fo.resolution_source, '') = '{RETRACTION_SOURCE}'
                 ) AND NOT EXISTS (
                     SELECT 1 FROM futures_outcomes fo
                      WHERE fo.market_id = futures_markets.id
                        AND COALESCE(fo.resolution_source, '') <> '{RETRACTION_SOURCE}'
                 ) THEN 0 ELSE 1 END"""


def banded_select_sql(n_tokens: int) -> str:
    """`SELECT_SQL` with the two band ranks prefixed onto its ORDER BY, nothing else.

    Built by surgery on `SELECT_SQL` itself rather than by restating it, so the
    two cannot drift: if the predicate changes, this changes with it, and if
    this ever stops being a pure re-ordering the guard that compares the two
    heads fails.

    #7000 adds the fully-retracted rank as a SECOND term, after the played-game
    band and before the inherited ordering — see
    :data:`RETRACTED_COHORT_RANK_SQL` for the two yields that fix that position.

    """
    head, sep, tail = SELECT_SQL.partition("ORDER BY")
    if not sep:  # pragma: no cover — a SELECT_SQL with no ORDER BY is a bug
        raise ValueError("SELECT_SQL has no ORDER BY to prefix")
    return (
        f"{head}ORDER BY {band_rank_sql(n_tokens)},\n"
        f"             {RETRACTED_COHORT_RANK_SQL},\n"
        f"             {tail.lstrip()}"
    )


def row_is_in_band(external_id: Optional[str], tokens: list[str]) -> bool:
    """The Python reading of the same membership, for the run's own report.

    The batch's band count is computed here rather than by a second query: one
    selection, one answer. The tokens carry `LIKE`'s ``%`` wildcards, so strip
    them to get the literal the ticker must contain.
    """
    if not external_id:
        return False
    return any(tok.strip("%") in external_id for tok in tokens)


#: What the batch does NOT cover. Reported every run so a bounded sweep can never
#: read as a complete one. `never_swept` / `provisional_recheck` split the eligible
#: population by which of the two selection reasons put the row there, because they
#: behave differently: the never-swept tail can only shrink (the poller writes
#: `expiration_time` on every upsert), while the provisional set refills every time
#: a market is swept before it settles.
COUNT_SQL = f"""
    SELECT
        count(*) AS eligible_total,
        count(*) FILTER (
            WHERE commence_time IS NOT NULL AND commence_time < :purge_floor
        ) AS excluded_purged,
        count(*) FILTER (WHERE expiration_time IS NULL) AS never_swept,
        count(*) FILTER (
            WHERE expiration_time IS NOT NULL
              AND (resolution_date IS NULL OR resolution_date >= expiration_time)
        ) AS provisional_recheck,
        -- #7000: how big the promoted cohort still is. APPENDED, never inserted:
        -- `totals` is read positionally, so a new column may only go last.
        -- Population-level rather than per-batch because the batch's rows are a
        -- fixed 5-tuple that `handle()` unpacks by position, and widening that
        -- to report a counter would be a row-contract change for a log line.
        count(*) FILTER (
            WHERE EXISTS (
                      SELECT 1 FROM futures_outcomes fo
                       WHERE fo.market_id = futures_markets.id
                         AND COALESCE(fo.resolution_source, '') = '{RETRACTION_SOURCE}'
                  )
              AND NOT EXISTS (
                      SELECT 1 FROM futures_outcomes fo
                       WHERE fo.market_id = futures_markets.id
                         AND COALESCE(fo.resolution_source, '') <> '{RETRACTION_SOURCE}'
                  )
        ) AS fully_retracted_total
    FROM futures_markets
    WHERE source = 'kalshi'
      AND status = 'open'
      AND external_id IS NOT NULL
      AND (expiration_time IS NULL
           OR resolution_date IS NULL
           OR resolution_date >= expiration_time)
"""

#: `updated_at` is BOUND, not `now()`: the two date columns and the stamp then come
#: from one instant the caller controls, so the guard can assert on the exact
#: parameters that reach the driver instead of on a value the database invents.
#:
#: THE STATUS HALF — CAL-P1019 / #2722. Until this change the only way a Kalshi row
#: could stop claiming to be open was a DATE predicate going past
#: (`status <> 'resolved' AND resolution_date < now()`, #1818's repair). Measured at
#: the venue 2026-09-02: of 49 sampled markets Kalshi had already settled, **10 (20%)
#: still carry a future `close_time`** because they finalised EARLY, so no date field
#: reaches them — ever. Meanwhile this sweep was reading `status` off every leg of
#: every candidate and throwing it away.
#:
#: So the write is conditional on the VENUE's own word (`derive_venue_settlement`),
#: never on a clock: `venue_settled` is true only when the event has legs and every
#: one of them is `settled`/`finalized`. `ELSE status` — not a plain assignment —
#: because this statement also runs for the rows the venue still lists as open, and
#: those must come out of it byte-identical.
#:
#: IT WRITES `status` AND `settled_at`, AND NOTHING THAT IS A GRADE. #1852's line is
#: unchanged and #2722 restates it: `is_winner`, prices and probabilities are a
#: different defect with a different rail, and moving a date and a grade in one pass
#: is how #1852 happened. `test_the_update_never_writes_a_grade` holds that boundary
#: against the statement text.
#:
#: The two dates became COALESCE for one reason: a settled row the venue gives no
#: derivable date for must still be able to stop looking open. Its write arrives with
#: `resolution_date = None`, and a plain assignment would blank a date we already
#: hold in order to record a status. For every row that HAS a derived date the two
#: spellings are identical, so no existing behaviour moves.
UPDATE_SQL = """
    UPDATE futures_markets
    SET resolution_date = COALESCE(:resolution_date, resolution_date),
        expiration_time = COALESCE(:expiration_time, expiration_time),
        status = CASE WHEN :venue_settled THEN 'resolved' ELSE status END,
        settled_at = CASE WHEN :venue_settled
                          THEN COALESCE(settled_at, :updated_at)
                          ELSE settled_at END,
        updated_at = :updated_at
    WHERE id = :id
"""


#: The void fact, #7035 — a SECOND statement rather than two more columns on the
#: one above, and the separation is deliberate on three counts.
#:
#: 1. :data:`UPDATE_SQL` runs for EVERY row in the batch and must come out
#:    byte-identical for the rows the venue still lists as open; its bind set is
#:    pinned by ``tests/integration/test_kalshi_sweep_settlement_bind_pg.py``.
#:    This one runs only for the rows that voided — 77 events in 14 days,
#:    measured — so the hot path is untouched.
#: 2. :data:`UPDATE_SQL` is deliberately SQLite-drivable, because the band
#:    guards execute it against ``sqlite://``. ``jsonb`` is not, and forcing the
#:    merge into that statement would either break those guards or push the
#:    write into Python, where gotcha #4 (a JSONB ORM assignment that silently
#:    does nothing) is waiting.
#: 3. It writes ``market_metadata`` and nothing else — no status, no date, and
#:    above all no grade. #1852's line holds: a void says the venue named NO
#:    outcome, which is the opposite of a winner, and nothing here may be read
#:    as one.
#:
#: MERGED, NOT ASSIGNED. ``COALESCE(...) || jsonb_build_object(...)`` so a row
#: already carrying ``market_metadata["shape"]`` keeps it. A plain assignment
#: would blank the side-kind metadata the serializers read in order to record a
#: status fact, which is the same class of loss the COALESCEd dates above exist
#: to avoid.
VOID_UPDATE_SQL = """
    UPDATE futures_markets
    SET market_metadata = COALESCE(market_metadata, '{}'::jsonb)
                          || jsonb_build_object(
                                 'venue_voided', true,
                                 'venue_voided_at', CAST(:updated_at AS text)
                             )
    WHERE id = :id
"""


#: The NEGATIVE half of the same fact — #7035, CERT-3324's repair.
#:
#: "We asked the venue about this row and it named a result." Written ONLY by the
#: already-resolved arm (:data:`RESOLVED_VOID_SELECT_SQL`), and it exists because
#: that arm's refusals must be as durable as its findings: 10 of 14 sampled rows
#: are graded at the venue, and a refusal that leaves no trace is re-asked every
#: 10 minutes forever.
#:
#: 🔴 IT IS NOT A GRADE AND MUST NEVER BE READ AS ONE. It records that a QUESTION
#: was answered, not what the answer was — no winner, no price, no status.
#: #1852's line is unchanged: the row stays exactly as ungraded as it was, and
#: the rail that grades it is band 1 of `_backfill_kalshi_winners`, untouched
#: here. The only thing this stamp may ever do is stop THIS arm asking again.
#:
#: Merged, not assigned, for :data:`VOID_UPDATE_SQL`'s reason: a plain assignment
#: would blank the side-kind metadata the serializers read in order to record a
#: bookkeeping fact.
VOID_CHECKED_UPDATE_SQL = """
    UPDATE futures_markets
    SET market_metadata = COALESCE(market_metadata, '{}'::jsonb)
                          || jsonb_build_object(
                                 'venue_void_checked_at', CAST(:updated_at AS text)
                             )
    WHERE id = :id
"""


# ---------------------------------------------------------------------------
# The archive read — #2722, the rows whose legs have left the live API
# ---------------------------------------------------------------------------
#
# WHY NO RUN COULD SEE THEM — two defects, both read off the current source and
# nine exact production rows on 2026-10-15.
#
# 1. THE READ. `run_backfill` reads each candidate with
# `get_event(ticker, with_nested_markets=True)`, and Kalshi's own spec says what
# that read omits: "Historical markets settled before the historical cutoff will
# not be included" (GetEvent, docs/openapi.yaml, saved with Measurement's
# 2026-10-15 run). The EVENT is always served; its legs are not. So once a
# market is archived the read answers with an event and no markets, the row is
# counted `unresolvable_at_venue`, nothing is written, and it keeps its slot.
# Measured 2026-10-15 on nine exact events still `open` in our table: all nine
# live listings empty, all nine archive listings populated, 80/80 legs
# `finalized`.
#
# 2. THE WINDOW. The population sweep never reaches them anyway. Its batch is
# `[offset, offset + 500)` of an ordering led by two STICKY ranks — the
# played-game band (#3284) and the fully-retracted cohort (#7000, 1,648 rows
# at the 2026-10-15 04:21Z run). A written row rotates only to the back of its
# own rank, every row in the window is written (`stranded: 0`), so the offset
# holds at 5 and the ~3,600 rows in neither rank are never selected. None of
# the nine is in either rank (no band date, no retracted leg), and that run
# counted `unresolvable_at_venue: 0` — not one of them was in its batch. Two
# more (11757847, 54069617) are also behind the 86-day retention floor.
#
# So the archive read rides its OWN bounded walk, :func:`run_archive_settlements`:
# a keyset over `id` across every open Kalshi row, a persisted position, one
# batch a night inside the same task — once activated, which this code does not
# do (see the ACTIVATION note above that function). A keyset is a traversal by construction —
# no rank and no write can move a row behind the cursor — and it ignores the
# retention floor, because the archive answers past it.
#
# THE READ IS ONE EXACT EVENT, EXHAUSTED, OR IT IS NOTHING. `GET
# /historical/markets?event_ticker=` through #683's certified primitive
# (`KalshiAPIService.get_historical_markets`, which raises on a 429 and on a
# malformed 200). Every leg must name the event we asked for and no ticker may
# repeat; the cursor must run out inside the page bound. Anything short of
# that — a 429, a malformed page, a looping cursor, a foreign leg, a listing
# that is still going at the bound, a spent budget — returns no legs, so the
# row is written by nothing and is asked again next cycle. An exhausted EMPTY
# listing is also no legs: an empty 200 is a response shape (gotcha #53).
#
# IT FEEDS THE SAME READS, NOTHING NEW. The legs go into the same
# `derive_venue_settlement` / `derive_venue_void` / `derive_resolution_window`
# calls and the same `UPDATE_SQL` as a live payload. Pending legs keep the row
# open, a void is a void, and no grade, price or snapshot is written (#1852).
# The walk writes ONLY what the archive proved: a row whose live read still
# carries legs is left to the arms that own live rows.

#: Rows ONE archive walk reads. Each costs one live `get_event`, plus archive
#: pages only when the live read came back legless. The population sweep spends
#: 500 live reads in ~63 s (2026-10-15 04:21Z), so 1,000 is ~2 minutes of a 900 s
#: task and covers ~10,000 open rows in about ten nights.
ARCHIVE_WALK_BATCH = 1000

#: Archive pages ONE walk may request, across every row in it. Every specimen
#: fit in one page (largest: 32 legs), so this is a full batch of legless rows
#: plus slack for multi-page events; a run that spends it stops asking, and the
#: cursor stops at the first row left owed.
ARCHIVE_REQUESTS_PER_RUN = 1200

#: Pages one event may take before its listing counts as unread. 5 x 200 = 1,000
#: legs, against a largest measured specimen of 32.
ARCHIVE_EVENT_MAX_PAGES = 5

#: The primitive's own maximum page size.
ARCHIVE_PAGE_LIMIT = 200


@dataclass
class ArchiveBudget:
    """One run's allowance of archive pages, shared by every row in the run.

    `tripped` is set by the first 429 and stops every archive read that has not
    yet STARTED: the venue asked us to slow down, and the rows behind it are
    re-asked next cycle rather than spent into more 429s.

    It cancels nothing already sent. Reads share the run's semaphore, so up to
    ``concurrency`` requests (6 in production) can be in flight when the first
    429 comes back; they complete, and their rows land as whatever they
    answered — another 429 is owed like the first. CERT-4137 measured exactly
    that at production concurrency: six started before the 429, none after.
    """

    requests_left: int = ARCHIVE_REQUESTS_PER_RUN
    requests: int = 0
    tripped: Optional[str] = None


async def read_archived_event_legs(
    client, event_ticker: str, budget: ArchiveBudget
) -> tuple[Optional[list], str]:
    """``(legs, outcome)`` for one event's archive listing.

    ``legs`` is set ONLY when ``outcome == "read"``: the listing was exhausted,
    every leg names ``event_ticker`` and no ticker repeats. Every other outcome
    returns ``None``: ``empty`` (exhausted, no legs), ``budget``,
    ``rate_limited``, ``malformed``, ``error``, ``wrong_event``, ``truncated``.
    """
    legs: dict = {}
    cursor: Optional[str] = None
    seen: set = set()
    for _page in range(ARCHIVE_EVENT_MAX_PAGES):
        if budget.tripped is not None:
            return None, "rate_limited"
        if budget.requests_left <= 0:
            return None, "budget"
        budget.requests_left -= 1
        budget.requests += 1
        try:
            markets, next_cursor = await client.get_historical_markets(
                event_ticker=event_ticker, limit=ARCHIVE_PAGE_LIMIT, cursor=cursor
            )
        except KalshiArchiveResponseMalformed:
            return None, "malformed"
        except Exception as exc:  # noqa: BLE001 — the row stays owed
            if _is_rate_limited(exc):
                budget.tripped = f"429 on {event_ticker}"
                return None, "rate_limited"
            return None, "error"
        for market in markets:
            if market.get("event_ticker") != event_ticker:
                return None, "wrong_event"
            if market["ticker"] in legs:
                return None, "malformed"
            legs[market["ticker"]] = market
        if not next_cursor:
            return (list(legs.values()), "read") if legs else (None, "empty")
        if next_cursor == cursor or next_cursor in seen:
            return None, "malformed"
        seen.add(next_cursor)
        cursor = next_cursor
    return None, "truncated"


async def run_backfill(
    *,
    session_maker: Callable,
    client_factory: Callable[[], object],
    limit: int = 200,
    offset: int = 0,
    apply: bool = False,
    concurrency: int = 6,
    now: Optional[datetime] = None,
    rows: Optional[list] = None,
    void_capture_only: bool = False,
    venue_settled_legs: Optional[dict] = None,
    archive_requests: int = 0,
    archive_only: bool = False,
) -> dict:
    """Select, derive and (optionally) write. Every dependency is a parameter.

    `session_maker` and `client_factory` are injected rather than imported at the
    call site so the composed guard can drive this whole path — selection,
    derivation, and the two-column UPDATE — against a seeded table and a faked
    venue. `now` is a parameter for the same reason the derivation takes no clock
    (gotcha #44): the retention floor must not move under a test.

    `rows` (#4655) SUPPLIES the batch instead of selecting it, and exists so the
    event-driven arm can share this function's derivation and write byte for byte
    rather than growing a second copy of them. The caller has already decided
    WHICH rows; everything after that decision — the venue read, the settlement
    read, the window derivation, `UPDATE_SQL` — is the same code on the same
    tuple shape `(id, external_id, resolution_date, commence_time, market_tier)`.
    The population counters are the one thing that cannot be shared, because
    "how many rows are still eligible" is a question about the population sweep's
    predicate and a targeted batch is not a page of it; they report `-1`, the
    module's existing "not measured" value, rather than a number from the wrong
    denominator.

    `void_capture_only` (#7035, CERT-3324's repair) is the already-resolved arm's
    write policy, and it is a SUBTRACTION from this function rather than an
    addition to it: the batch is read and classified exactly as any other, and
    then `UPDATE_SQL` is not run for it.

    🔴 THE FLAG EXISTS TO BOUND A BLAST RADIUS, NOT TO SAVE A STATEMENT. Those
    rows are already `resolved`, so `UPDATE_SQL`'s status and `settled_at` arms
    are no-ops on them by construction — but its two date columns are NOT:
    `resolution_date = COALESCE(:resolution_date, resolution_date)` OVERWRITES a
    stored date whenever the venue yields one. That is right for a row this sweep
    is closing and wrong for a row it is only explaining. #7035 ships one fact and
    writes one fact; a capture that quietly re-dated 489 settled rows would be a
    different change wearing this one's name.

    `venue_settled_legs` (#2722 / CERT-4118) maps an event ticker to the market
    tickers the caller already saw the venue list as settled. A read whose legs
    do not show every one of them terminal is a STALE read, not a refusal, and
    its ticker is reported in ``unconfirmed_tickers`` beside an empty or missing
    event. The derivation and write are unchanged by it.

    It also turns the refusals durable: with the flag set, a row the venue has
    SETTLED but GRADED is stamped `venue_void_checked_at`
    (:data:`VOID_CHECKED_UPDATE_SQL`) so this arm never asks again. Without it,
    that stamp is never written — the open-row population must stay re-askable,
    and marking thousands of healthy rows "checked" to record a question nobody
    asked of them is exactly the silent widening this flag prevents.

    `archive_requests` (#2722, archive reach) is how many archive pages this run
    may spend on rows whose live event read came back with an event and no legs
    (:func:`read_archived_event_legs`). 0 — the default — is the old behaviour
    exactly: no archive read, and the row is `unresolvable_at_venue`.

    `archive_only` is the archive walk's write policy, a SUBTRACTION like
    `void_capture_only`: a row whose live read still carries legs is counted
    (`archive_walk_live_rows`) and not written, so the walk writes nothing the
    archive did not prove.
    """
    now = now or datetime.now(timezone.utc)
    archive_budget = (
        ArchiveBudget(requests_left=int(archive_requests))
        if archive_requests and archive_requests > 0
        else None
    )
    purge_floor = now - timedelta(days=PROVABLY_PURGED_AGE_DAYS)
    band_tokens = past_event_band_tokens(now)

    supplied = rows is not None
    if supplied:
        rows = list(rows)
        eligible_total = excluded_purged = never_swept = provisional_recheck = -1
        fully_retracted_total = -1
    else:
        async with session_maker() as session:
            rows = (
                await session.execute(
                    text(banded_select_sql(len(band_tokens))),
                    {
                        "purge_floor": purge_floor,
                        "limit": limit,
                        "offset": offset,
                        **band_bind_params(band_tokens),
                    },
                )
            ).all()
            totals = (
                await session.execute(text(COUNT_SQL), {"purge_floor": purge_floor})
            ).first()

        eligible_total = int(totals[0]) if totals else -1
        excluded_purged = int(totals[1]) if totals else -1
        never_swept = int(totals[2]) if totals else -1
        provisional_recheck = int(totals[3]) if totals else -1
        fully_retracted_total = int(totals[4]) if totals else -1

    stats = {
        "eligible_total": eligible_total,
        "excluded_purged": excluded_purged,
        # The two selection reasons, reported apart. `never_swept` is the original
        # backlog and can only shrink; `provisional_recheck` is the population that
        # refills whenever a market is swept before the venue settles it, and is the
        # reason this sweep is not a one-off (CAL-P992).
        "never_swept": never_swept,
        "provisional_recheck": provisional_recheck,
        # #7000: the cohort promoted to second rank — every leg retracted, so no
        # grading band in `backfill_winners` can ever ask about it. Unlike
        # `candidates_in_band` this is the POPULATION, not the batch (the batch's
        # rows are a fixed 5-tuple). It should fall as the sweep walks the cycle;
        # a flat number across a full wrap means the promotion is not reaching
        # them and is the thing to re-measure.
        "fully_retracted_total": fully_retracted_total,
        "candidates": len(rows),
        # #3284: how much of this batch the played-game band actually supplied.
        # The band is an ORDER, so this is the number that says whether it is
        # working: a batch that is mostly band is a batch of rows the venue can
        # answer for, and when the band drains this falls and the sweep is back
        # to walking the population — which is the correct steady state, not a
        # regression. Reported beside `newly_past` so the yield is auditable run
        # to run without re-deriving the cohort.
        "band_days": len(band_tokens),
        "candidates_in_band": sum(1 for r in rows if row_is_in_band(r[1], band_tokens)),
        "moved_earlier": 0,
        "unchanged": 0,
        "newly_past": 0,
        "fallback_no_close_time": 0,
        "unresolvable_at_venue": 0,
        "errors": 0,
        # #2722, the settlement half. `venue_settled` is the yield that matters
        # now: rows this batch stopped calling open because Kalshi says they are
        # over. `venue_partially_settled` is reported beside it so an event
        # settling leg by leg reads as the expected state it is rather than as a
        # miss, and `settled_without_date` counts the rows that could only be
        # reached this way — the date columns had nothing to say about them.
        "venue_settled": 0,
        "venue_partially_settled": 0,
        "settled_without_date": 0,
        # #7035, the void half. A SUBSET of `venue_settled`, never a sibling of
        # it: a void is a settlement the venue declined to grade, so every row
        # counted here is already counted above. Reported apart because the two
        # need opposite repairs downstream — a graded settlement wants its
        # winner backfilled, a void wants the fixture to stop claiming a result
        # nobody ever reported.
        "venue_voided": 0,
        # The refusals, so a run that voids nothing is legible. `void_refused`
        # is dominated by `graded` on a healthy population; a run where it is
        # dominated by `result_absent` is reading a payload shape that has
        # moved, which is the failure this counter exists to make loud
        # (gotcha #53 — "it returned" is not "it worked").
        "void_refused_result_absent": 0,
        # #7035 / CERT-3324. The already-resolved arm's OTHER terminal answer:
        # the venue settled this row and named a result. Counted because it is
        # the majority answer on that population (10 of 14 sampled) and a run
        # where it is 0 while `venue_voided` is also 0 means the arm asked
        # nothing, which is a different fact from "nothing voided".
        "void_refused_graded": 0,
        # #2722 / CERT-4118: reads that could not confirm what the venue said.
        # A SUBSET of the batch, overlapping `unresolvable_at_venue` for the
        # empty/missing event: it counts the reads a caller holding the venue's
        # settled list must ask again, not a fact about the market.
        "venue_read_unconfirmed": 0,
        # #2722, archive reach. One counter per outcome of the archive read, so
        # a run that settles nothing from the archive says why. `archive_read`
        # rows go on through the ordinary reads below; every other outcome
        # leaves the row unwritten and owed.
        "archive_read": 0,
        "archive_empty": 0,
        "archive_budget": 0,
        "archive_rate_limited": 0,
        "archive_malformed": 0,
        "archive_error": 0,
        "archive_wrong_event": 0,
        "archive_truncated": 0,
        "archive_requests": 0,
        # A SUBSET of `venue_settled`: the rows only the archive could settle.
        "venue_settled_from_archive": 0,
        # `archive_only`: rows left alone because the live read had legs.
        "archive_walk_live_rows": 0,
    }
    samples: list[dict] = []
    archive_settled_samples: list[dict] = []
    # #2722: rows whose archive read was never answered because THIS run ran
    # out — a 429 or a spent budget. Transient by nature, so the archive walk
    # stops its cursor at the first of them rather than skipping a cycle.
    archive_owed_tickers: list[str] = []
    void_samples: list[dict] = []
    void_ids: list[int] = []
    void_checked_ids: list[int] = []
    # #2722: WHICH rows errored, not only how many. The settled feed moves its
    # watermark past a window and must carry these tickers as a retry it owes.
    errored_tickers: list[str] = []
    # #2722 / CERT-4118: the reads that ANSWERED but proved nothing — an empty or
    # missing event, or legs that contradict the caller's settled list. Not
    # errors (the run is not failing), and not absence (gotcha #53).
    unconfirmed_tickers: list[str] = []

    if not rows:
        # Not a success. Either the migration has not run, or the floor has
        # excluded everything left — two very different facts, so print both
        # numbers rather than one word.
        stats["writes_prepared"] = 0
        stats["writes_applied"] = 0
        return {
            "mode": "APPLY" if apply else "DRY_RUN",
            "measured_at": now.isoformat(),
            "purge_floor": purge_floor.isoformat(),
            "zero_yield": True,
            "zero_yield_reason": (
                # #4655: a supplied batch has no offset and no population
                # denominator, so the population sentence would be four numbers
                # of `-1` dressed up as a diagnosis. Say the one true thing.
                "no rows supplied: the caller's selection matched nothing"
                if supplied
                else f"no candidates at offset {offset}: {eligible_total} rows still "
                f"eligible ({never_swept} never swept, {provisional_recheck} holding "
                f"a provisional date), {excluded_purged} of them past the purge "
                "floor. If eligible_total is 0 the migration may not have run; if it "
                "equals excluded_purged the recoverable population is exhausted."
            ),
            "stats": stats,
            "newly_past_samples": [],
            # Same keys as the full report below. An empty batch and a batch
            # that voided nothing must be the same SHAPE to a reader, or every
            # consumer grows a `.get`.
            "venue_voided_samples": [],
            "archive_settled_samples": [],
            "archive_owed_tickers": [],
            "errored_tickers": [],
            "unconfirmed_tickers": [],
        }

    sem = asyncio.Semaphore(concurrency)
    client = client_factory()

    # #8586: the same single-contest rule the poller uses, so the two writers of
    # `resolution_date` cannot disagree. Lazy — `app.tasks.kalshi` is heavy and
    # this module is imported by scripts.
    from app.tasks.kalshi import _is_dated_fixture_ticker, _is_kalshi_game_ticker

    async def handle(row) -> Optional[dict]:
        market_id, ticker, stored_rd, commence, tier = row

        async with sem:
            try:
                event = await client.get_event(ticker, with_nested_markets=True)
            except Exception:
                stats["errors"] += 1
                errored_tickers.append(ticker)
                return None

        markets = (event or {}).get("markets") or []
        from_archive = False
        if (
            not markets
            and archive_budget is not None
            and isinstance(event, dict)
            and event.get("event_ticker") == ticker
        ):
            # #2722, archive reach. The venue served THIS event and none of its
            # legs, which is what GetEvent does once they are archived. Only an
            # event that names our ticker earns the read: `None` (a 404, or
            # three swallowed failures) proves nothing about where the legs went.
            async with sem:
                legs, outcome = await read_archived_event_legs(
                    client, ticker, archive_budget
                )
            stats[f"archive_{outcome}"] += 1
            if outcome in ("rate_limited", "budget"):
                archive_owed_tickers.append(ticker)
            if outcome in ("rate_limited", "malformed", "error"):
                stats["errors"] += 1
                errored_tickers.append(ticker)
                return None
            if legs:
                markets = legs
                from_archive = True
        elif markets and archive_only:
            stats["archive_walk_live_rows"] += 1
            return None
        if not markets:
            # 200-with-no-markets and 404 are NOT the same fact, but neither
            # yields a date. Counted apart from errors so a zero-yield run
            # cannot read as a clean one.
            stats["unresolvable_at_venue"] += 1
            # #2722 / CERT-4118. Nor is either proof the event is gone: an empty
            # 200 is a response shape (gotcha #53), and `get_event` returns None
            # for a 404 AND after three swallowed failures (5xx, timeout, 429s).
            # Reported by name so a caller that knows the venue settled this
            # event can ask again rather than forget it.
            stats["venue_read_unconfirmed"] += 1
            unconfirmed_tickers.append(ticker)
            return None

        expected = (venue_settled_legs or {}).get(ticker)
        if expected:
            # #2722 / CERT-4118. The caller saw these legs listed settled. If the
            # event read does not show every one terminal, this read is older
            # than the listing, and the listing will not name the leg again.
            leg_status = {
                m.get("ticker"): (m.get("status") or "").strip().lower() for m in markets
            }
            if any(leg_status.get(leg) not in VENUE_SETTLED_STATUSES for leg in expected):
                stats["venue_read_unconfirmed"] += 1
                unconfirmed_tickers.append(ticker)

        # #2722 — the venue's own word, off the payload we already have. Read
        # BEFORE the date derivation and independently of it, because that is
        # the whole point: settlement must not be reachable only through a date.
        settlement = derive_venue_settlement([m.get("status") for m in markets])
        if settlement.settled:
            stats["venue_settled"] += 1
            if from_archive:
                stats["venue_settled_from_archive"] += 1
                if len(archive_settled_samples) < 15:
                    archive_settled_samples.append(
                        {"id": market_id, "ticker": ticker, "legs": len(markets)}
                    )
        elif settlement.reason == "partially_settled":
            stats["venue_partially_settled"] += 1

        # #7035 — off the SAME payload, for no extra venue call, exactly as the
        # settlement read above was added to the date read before it. `result`
        # is the one field that separates "the venue decided this" from "the
        # venue retired it at a fair price", and we were discarding it: a
        # postponed fixture stored as `status='resolved'` with every leg
        # ungraded, indistinguishable from a played game we had simply not
        # graded yet, and so it sat under "No result reported" forever.
        #
        # `.get("result")` and not `["result"]`: a payload that omits the key
        # reaches `derive_venue_void` as None and is REFUSED there, which is the
        # answer we want. A leg we did not read is not a leg the venue declined
        # to grade.
        void = derive_venue_void(
            [m.get("status") for m in markets],
            [m.get("result") for m in markets],
        )
        if void.voided:
            stats["venue_voided"] += 1
            void_ids.append(market_id)
            if len(void_samples) < 15:
                void_samples.append(
                    {
                        "id": market_id,
                        "ticker": ticker,
                        "tier": tier,
                        "legs": void.legs_total,
                    }
                )
        elif void.reason == "result_absent":
            stats["void_refused_result_absent"] += 1
        elif void.reason == "graded" and void_capture_only:
            # #7035 / CERT-3324 — the refusal that must be remembered. `graded`
            # is TERMINAL at the venue: a finalized leg carrying yes/no does not
            # later become ungraded, so this row will never be a void and asking
            # it again can only cost a call. Recorded here and written below.
            #
            # Deliberately NOT `else`. The other refusals — `not_settled`,
            # `result_absent`, `mismatched_inputs` — are all "we could not tell
            # yet", and stamping one of those would retire a row the venue has
            # simply not finished. Only the answer that cannot change is durable.
            stats["void_refused_graded"] += 1
            void_checked_ids.append(market_id)

        window = derive_resolution_window(
            [
                _Leg(
                    _parse(m.get("close_time")),
                    _parse(venue_backstop(m)),
                    _parse(m.get("expected_expiration_time")),
                )
                for m in markets
            ],
            single_contest=bool(_is_kalshi_game_ticker(ticker or ""))
            or _is_dated_fixture_ticker(ticker),
        )
        if window.resolution_date is None:
            stats["unresolvable_at_venue"] += 1
            if not settlement.settled:
                return None
            # Settled at the venue with no date we can derive. The row still
            # stops claiming to be open: "Kalshi says this is over" is a fact
            # about the market, not about our date columns, and the COALESCEd
            # UPDATE leaves whatever date we hold exactly where it is.
            stats["settled_without_date"] += 1
            return {
                "id": market_id,
                "resolution_date": None,
                "expiration_time": None,
                "venue_settled": True,
                "updated_at": now,
            }
        if window.used_expiration_fallback:
            stats["fallback_no_close_time"] += 1

        if stored_rd is not None and window.resolution_date < stored_rd:
            stats["moved_earlier"] += 1
            if stored_rd > now >= window.resolution_date:
                stats["newly_past"] += 1
                if len(samples) < 15:
                    samples.append(
                        {
                            "id": market_id,
                            "ticker": ticker,
                            "tier": tier,
                            "was": stored_rd.isoformat(),
                            "now": window.resolution_date.isoformat(),
                        }
                    )
        else:
            stats["unchanged"] += 1

        return {
            "id": market_id,
            "resolution_date": window.resolution_date,
            "expiration_time": window.expiration_time,
            "venue_settled": settlement.settled,
            "updated_at": now,
        }

    try:
        results = await asyncio.gather(*(handle(r) for r in rows))
    finally:
        # `BaseAPIClient` exposes `close()` and no `__aenter__`, so `async with`
        # on the service raises AttributeError. Explicit try/finally instead.
        close = getattr(client, "close", None)
        if close is not None:
            maybe = close()
            if asyncio.iscoroutine(maybe):
                await maybe

    writes = [r for r in results if r]
    stats["writes_prepared"] = len(writes)

    if apply and writes and not void_capture_only:
        async with session_maker() as session:
            for chunk_start in range(0, len(writes), 500):
                chunk = writes[chunk_start : chunk_start + 500]
                for w in chunk:
                    await session.execute(text(UPDATE_SQL), w)
                await session.commit()
        stats["writes_applied"] = len(writes)
    else:
        stats["writes_applied"] = 0

    # #7035. Its own pass, after the settlement writes have committed, so a
    # failure here can never leave a row stamped "the venue voided this" that
    # is not also stamped "the venue settled this" — the void is a refinement
    # of the settlement and must not be able to outrun it. Chunked and
    # committed on the same 500 boundary as the loop above, for the same
    # reason (gotcha #13: long transactions on this table deadlock).
    if apply and void_ids:
        async with session_maker() as session:
            for chunk_start in range(0, len(void_ids), 500):
                for market_id in void_ids[chunk_start : chunk_start + 500]:
                    await session.execute(
                        text(VOID_UPDATE_SQL),
                        {"id": market_id, "updated_at": now.isoformat()},
                    )
                await session.commit()
        stats["void_writes_applied"] = len(void_ids)
    else:
        stats["void_writes_applied"] = 0

    # #7035 / CERT-3324 — the refusal stamp, LAST of the three passes and after
    # the void write has committed. The ordering is the same argument the void
    # pass makes against the settlement write one level up: these two statements
    # are mutually exclusive per row by construction (`voided` and `graded` are
    # different branches of one classifier), so the order cannot matter for
    # correctness — but if it ever did, the fact worth keeping is the finding,
    # not the bookkeeping, so the bookkeeping goes last and a failure here costs
    # a re-ask rather than a lost void.
    if apply and void_checked_ids:
        async with session_maker() as session:
            for chunk_start in range(0, len(void_checked_ids), 500):
                for market_id in void_checked_ids[chunk_start : chunk_start + 500]:
                    await session.execute(
                        text(VOID_CHECKED_UPDATE_SQL),
                        {"id": market_id, "updated_at": now.isoformat()},
                    )
                await session.commit()
        stats["void_checked_writes_applied"] = len(void_checked_ids)
    else:
        stats["void_checked_writes_applied"] = 0

    if archive_budget is not None:
        stats["archive_requests"] = archive_budget.requests
        stats["archive_rate_limit_stop"] = archive_budget.tripped

    report = {
        "mode": "APPLY" if apply else "DRY_RUN",
        "measured_at": now.isoformat(),
        "purge_floor": purge_floor.isoformat(),
        "offset": offset,
        "zero_yield": len(writes) == 0,
        "stats": stats,
        "newly_past_samples": samples,
        # #7035. Named tickers rather than a bare count, because the claim
        # "the venue voided this" is checkable at the venue in one request
        # (`/events/{ticker}?with_nested_markets=true`) and a report that only
        # carries a number cannot be audited that way.
        "venue_voided_samples": void_samples,
        # #2722, archive reach: the rows only the archive could settle, by name.
        "archive_settled_samples": archive_settled_samples,
        "archive_owed_tickers": archive_owed_tickers,
        "errored_tickers": errored_tickers,
        "unconfirmed_tickers": unconfirmed_tickers,
    }
    if stats["unresolvable_at_venue"] == len(rows) and not writes:
        # Every slot in the batch went to a row this script may not write. Those
        # rows keep their slot, so an unattended re-run selects them again.
        report["batch_fully_unresolvable"] = (
            f"all {len(rows)} selected rows were unresolvable at the venue and "
            "none can be written (a missing date is not a status change). "
            f"Re-running at --offset {offset} selects the same rows; advance the "
            "offset to reach the recoverable tail."
        )
    return report


# ---------------------------------------------------------------------------
# The rotating cursor — CAL-P998, measured on the first unattended-shaped run
# ---------------------------------------------------------------------------

#: Where the next batch starts. A ROTATING cursor, and it exists because the
#: first production run of this sweep under CAL-P998 selected 500 rows and wrote
#: zero.
#:
#: WHAT WAS MEASURED (2026-09-03 16:17 PT, `heroku run:detached`, `--limit 500
#: --apply`). Before and after on the exact selected batch: 411 rows with a NULL
#: `expiration_time` before and 411 after, 89 sealed before and 89 after, 0
#: converged. `pg_stat_statements` confirms the run happened and what it did:
#: `SELECT_SQL` **1 call, 500 rows, 185 ms**, `COUNT_SQL` 1 call — and **no
#: matching UPDATE statement recorded at all.** (The dyno's stdout is not
#: readable from the agent sandbox — `heroku logs` returns EPERM — so the
#: distinction between "ran and yielded nothing" and "never ran" was settled by
#: a second signal rather than assumed. Gotcha #53.)
#:
#: WHY, off the head of the batch itself:
#:
#:     KXTXPRIMARY-31D26   commence_time 2027-11-03   resolution_date 2027-11-03
#:                         expiration_time NULL       updated_at 2026-06-20
#:
#: `commence_time` equals the backstop — the poisoned-column shape #2771 named
#: (4,954 of 5,143 sealed rows carry `commence_time = expiration_time`). So the
#: retention floor, which is a `commence_time` test, reads these as recent and
#: admits them, while the venue purged them months ago and returns no markets.
#: They yield no date, and a row this script may not write is a row whose
#: `updated_at` is never refreshed — so under `ORDER BY updated_at ASC` it stays
#: at the head **forever**.
#:
#: #2771's rotation argument ("every write refreshes the stamp, so the sweep
#: rotates") is true only of rows that get written. Unwritable rows do not
#: rotate, and 500 of them are enough to jam the entire beat: 5,143 sealed rows
#: at 05:00Z became 5,137 seventeen hours later, which is what a jam looks like
#: from outside.
#:
#: The script's own docstring already names the remedy for a human — *"`--offset`
#: exists so an operator can advance past a stuck prefix rather than re-running
#: into it"*. An unattended beat has no operator, so it must do that itself.
#:
#: 🔴 **CERT-863 BLOCK (2026-09-04) — the offset alone could not wrap, so the
#: jam it skipped was never re-reached.** The cursor held TWO facts in one
#: number and they diverge. `offset` answers *"how far past the stuck prefix am
#: I"*; the wrap needs *"how much of the population has this cycle seen"*, and
#: on a stable, fully-writable suffix the first stops moving while the second
#: must keep going. The cert's exact-head reproduction — a 1,500-row population
#: whose first 500 are stranded, then three clean batches — printed
#: ``0 -> 500 -> 500 -> 500 -> 500``. Every clean batch strands nothing, so
#: `offset + stranded` re-returns 500 forever, the wrap test never fires, and
#: the only thing that ever sends the sweep back to the head is the 30-day TTL
#: below. A market that is unresolvable in September and finalized in October
#: therefore keeps rendering its dead last-trade price for up to a month — which
#: is the exact failure this whole ship claims to end, so the claim did not hold.
#:
#: The two facts are now stored as two, and the pair travels together in ONE
#: Redis value (``"<offset>:<scanned>"``) rather than two keys: a half-written
#: pair is a cursor that says a cycle is further along than the offset it
#: carries, which skips rows silently — the failure mode this repair exists to
#: remove. A legacy bare ``"500"`` left in Redis by the pre-repair beat parses as
#: ``(500, 0)``, so the first run after deploy starts where the old cursor
#: pointed and begins counting its cycle from there.
#:
#: 🔁 **VERSIONED at `:v2` by #3284.** An offset is a position in an ORDER, and
#: the played-game band changes that order — `375` under the old ordering names
#: a different 500 rows than `375` under the new one, so resuming on it would
#: skip an arbitrary slice of the population on the first run after deploy and
#: nothing would ever report that it had. Bumping the key retires the old value
#: without deleting it (it expires on its own TTL) and starts one clean cycle at
#: the head, which is exactly where the band is. Any future change to the ORDER
#: BY must bump this again for the same reason.
#:
#: 🔁 **VERSIONED at `:v3` by #7000**, under the standing instruction in the line
#: above. The fully-retracted rank (:data:`RETRACTED_COHORT_RANK_SQL`) is a new
#: ORDER BY term, so every offset banked under `:v2` names a different 500 rows
#: than it would under this ordering. One clean cycle from the head is also what
#: the change is FOR — the promoted cohort is at the head.
SWEEP_CURSOR_KEY = "bainluck:kalshi_resolution_sweep:offset:v3"

#: 30 days. Long enough that a fortnight of failed beats does not silently reset
#: the sweep to the jammed head; short enough that a stale cursor left behind by
#: a retired population expires instead of skipping rows forever.
#:
#: It is a BACKSTOP and must never be the mechanism. Before CERT-863's repair it
#: was the mechanism — expiry was the only path back to offset 0 — and a backstop
#: doing load-bearing work is how a 30-day dead-price window looked like a
#: working nightly sweep. The cycle wrap in :func:`next_cursor` now returns to
#: the head in ``ceil(eligible_total / limit)`` runs; at the measured 6,302
#: eligible rows and a 500-row batch that is ~13 nights, comfortably inside this.
SWEEP_CURSOR_TTL_S = 60 * 60 * 24 * 30


async def _read_cursor() -> tuple[int, int]:
    """``(offset, scanned)`` to start at. An unreadable cursor is the head.

    ``(0, 0)`` is the pre-cursor behaviour, so a Redis outage degrades this sweep
    to exactly what it did before the cursor existed rather than taking it down.

    A bare integer is the pre-CERT-863 encoding and is read as ``(offset, 0)``:
    the offset is still true, and starting that cycle's traversal count at zero
    only makes the first wrap after deploy late by at most one cycle. Guessing a
    `scanned` to match would be inventing a measurement.
    """
    try:
        from app.tasks.redis_state import get_async_redis_client

        raw = await get_async_redis_client().get(SWEEP_CURSOR_KEY)
        if isinstance(raw, bytes):
            raw = raw.decode()
        offset_s, _, scanned_s = str(raw).partition(":")
        return max(0, int(offset_s)), max(0, int(scanned_s or 0))
    except Exception:  # noqa: BLE001 — a missing cursor is a start, not a failure
        return 0, 0


async def _write_cursor(offset: int, scanned: int) -> bool:
    """Persist the pair. Returns whether it landed — the caller reports it.

    Swallowing this would be the worst option available: the run would look
    clean, the cursor would stay where it was, and the next beat would re-enter
    the same jam. So the boolean travels onto the summary and into the terminal.

    One key, one round trip, both numbers — see :data:`SWEEP_CURSOR_KEY` for why
    the pair must not be split across two keys.
    """
    try:
        from app.tasks.redis_state import get_async_redis_client

        await get_async_redis_client().set(
            SWEEP_CURSOR_KEY,
            f"{int(offset)}:{int(scanned)}",
            ex=SWEEP_CURSOR_TTL_S,
        )
        return True
    except Exception:  # noqa: BLE001
        return False


def next_cursor(
    *, offset: int, scanned: int, candidates: int, applied: int, eligible_total: int
) -> tuple[int, int]:
    """The next ``(offset, scanned)``, given what this batch could not move.

    ## The offset half — where the next batch starts

    ``candidates - applied`` is exactly the number of rows that KEPT their slot:
    a written row rotates to the back of `updated_at ASC` on its own (the write
    refreshes the stamp), an unwritten one does not. Advancing by that number —
    not by ``limit`` — is what makes the cursor track the jam rather than a
    batch size, so a run that writes 470 of 500 advances 30 and a run that
    writes none advances a full batch.

    A CLEAN BATCH HOLDS ITS OFFSET; IT DOES NOT RESET. This is the correction
    that the offset-500 measurement forced, and it is worth spelling out because
    the reset is the obvious first implementation and it re-enters the jam every
    other night. Measured 2026-09-03: offset 0 is 500 unwritable rows last
    touched in June, and offset 500 is 500 rows the poller touched today which
    all write cleanly. Under "reset to 0 when nothing was stranded" the sweep
    alternates jam / productive / jam / productive and burns half its nights.
    Holding the offset is also simply correct: when 500 rows rotate to the back,
    the row that was at position 1,000 is now at position 500, so the same
    offset points at fresh content.

    ## The scanned half — CERT-863, and why the offset cannot also do this job

    Holding the offset is right, and it is exactly what made the wrap
    unreachable: a run of clean batches strands nothing, so an offset-only
    cursor is CORRECTLY motionless while the cycle is in fact advancing through
    a rotating suffix. The two facts had to be separated. ``scanned`` accumulates
    ``candidates`` — the rows this cycle has actually looked at — and it is a
    fair count of traversal precisely BECAUSE the suffix rotates: a clean batch
    at a held offset reads 500 rows it has not read before this cycle.

    IT WRAPS ON TRAVERSAL, NOT ON ARITHMETIC LUCK. Once ``scanned + candidates``
    reaches the eligible population the cycle is done: offset and scanned both
    return to 0 and the next run re-reads the head — the stranded prefix
    included. That is the promise the module made and could not keep. The venue
    publishes `close_time` on finalize, so September's unresolvable row is
    October's necessary write, and it is now re-offered every
    ``ceil(eligible_total / limit)`` runs instead of once a month by expiry.

    The old walk-off-the-end guard is kept beside it rather than replaced.
    ``offset <= scanned`` holds for any cursor this function produces (stranded
    is never more than candidates), so on a consistent cursor the traversal test
    always fires first — but a legacy bare offset, or a population that shrank
    under the cursor, can present a high offset with a low scanned, and then the
    offset test is the one that saves the run from selecting nothing forever.
    """
    if candidates == 0:
        # Nothing at this offset: either the cursor is past the end of a
        # population that shrank, or the population is empty. Both are the end
        # of a cycle, not a failure — start the next one at the head.
        return 0, 0

    traversed = scanned + candidates
    advanced = offset + max(0, candidates - applied)

    if eligible_total <= 0 or traversed >= eligible_total or advanced >= eligible_total:
        return 0, 0
    return advanced, traversed


# ---------------------------------------------------------------------------
# The unattended entry point
# ---------------------------------------------------------------------------


async def run_sweep(
    *,
    limit: int = SWEEP_BATCH_LIMIT,
    concurrency: int = SWEEP_CONCURRENCY,
    apply: bool = True,
    offset: Optional[int] = None,
    session_maker: Optional[Callable] = None,
    client_factory: Optional[Callable[[], object]] = None,
    archive_walk: bool = False,
    withdraw_forgotten: bool = False,
) -> dict:
    """One bounded beat run, with terminal truth attached.

    THE TERMINAL IS THE POINT, not decoration. ``_tracked_run`` classifies this
    summary through ``app.utils.task_verdict``, and a summary with no terminal
    field is recorded as a success merely because the invocation returned —
    which is how three calibration tasks reported ``health: healthy`` while
    producing nothing (#1515). This sweep has a zero-yield mode that is a
    perfectly normal return value, so it must say which zero it is:

    * **complete** — the batch wrote what the venue gave it, OR nothing is
      eligible at all (the population really is drained).
    * **partial** — rows were selected and NOTHING could be written. The batch
      spent its whole slot on rows the venue would not resolve; the population
      did not move and the next run selects the same head. Never green.
    * **failed** — every selected row errored at the venue. That is an outage,
      not a drained population, and it must not read as either of the above.

    ``apply`` defaults to TRUE here and FALSE in ``run_backfill``, deliberately:
    the CLI's default must be the harmless one because a human types it, and the
    beat's default must be the useful one because nobody is there to pass a flag.

    ``offset`` defaults to the rotating cursor. Pass an explicit one only to pin
    a run; see :data:`SWEEP_CURSOR_KEY` for the measurement that made the cursor
    necessary — without it this beat writes zero rows every night, forever, and
    looks healthy doing it.

    ``archive_walk`` (#2722) defaults to FALSE, and the beat does not pass it:
    the walk writes historical status and dates across every open Kalshi row it
    reaches, which is a stored-value change over a population nobody has
    reviewed row by row. Deploying this code therefore activates nothing.
    Turning it on is its own reviewed change — see the ACTIVATION note above
    :func:`run_archive_settlements`.

    ``withdraw_forgotten`` (#12512) is passed by the beat: after the batch, rows
    behind the retention floor that the venue has no market for are withdrawn
    (:func:`run_forgotten_rows`), and so are award listings stored as settled
    before their ceremony (:func:`withdraw_unheld_awards`, #11334).
    """
    if offset is None:
        start, scanned = await _read_cursor()
    else:
        # An explicitly pinned run is a probe of one batch, not a step in the
        # cycle, so it starts that cycle's traversal count at zero rather than
        # crediting the pin against a cycle it did not walk.
        start, scanned = max(0, int(offset)), 0

    report = await run_backfill(
        session_maker=session_maker or default_session_maker(),
        client_factory=client_factory or KalshiAPIService,
        limit=limit,
        offset=start,
        apply=apply,
        concurrency=concurrency,
    )

    stats = report.get("stats") or {}
    candidates = int(stats.get("candidates") or 0)
    applied = int(stats.get("writes_applied") or 0)
    errors = int(stats.get("errors") or 0)
    eligible = int(stats.get("eligible_total") or 0)

    nxt, nxt_scanned = next_cursor(
        offset=start,
        scanned=scanned,
        candidates=candidates,
        applied=applied,
        eligible_total=eligible,
    )
    # BOTH halves must be unchanged to skip the write. The offset alone standing
    # still is the normal healthy case (a clean batch holds it) and it is exactly
    # when `scanned` is moving — skipping the write on the offset alone is how
    # cycle progress would be dropped every productive night, which is the
    # CERT-863 defect rebuilt inside the optimisation that was meant to be free.
    unchanged = nxt == start and nxt_scanned == scanned
    persisted = True if unchanged else await _write_cursor(nxt, nxt_scanned)

    report["offset"] = start
    report["next_offset"] = nxt
    report["scanned_before"] = scanned
    report["next_scanned"] = nxt_scanned
    # The cycle closed on this run: the next beat re-reads the head, stranded
    # prefix included. Named on the summary because "the sweep went back to 0"
    # must be legible as a completed traversal rather than as a lost cursor.
    report["cycle_wrapped"] = nxt == 0 and nxt_scanned == 0 and start != 0
    report["stranded"] = max(0, candidates - applied)
    report["cursor_persisted"] = persisted

    if not persisted:
        # Progress may have been made and it is silently unresumable: the next
        # beat re-enters this exact batch and the jam returns. The typeahead
        # index builder makes the same call for the same reason (#1866).
        report["terminal"] = "failed"
        report["terminal_reason"] = (
            f"cursor not persisted — the next run repeats offset {start} "
            f"instead of advancing to {nxt}"
        )
    elif candidates and errors >= candidates:
        report["terminal"] = "failed"
        report["terminal_reason"] = (
            f"all {candidates} selected rows errored at the venue"
        )
    elif candidates and applied == 0:
        report["terminal"] = "partial"
        report["terminal_reason"] = (
            f"{candidates} rows selected, 0 written — "
            f"{stats.get('unresolvable_at_venue')} unresolvable at the venue; "
            f"cursor advanced {start} -> {nxt} so the next run does not re-enter it"
        )
    else:
        report["terminal"] = "complete"

    # The population this run did NOT reach, carried on the summary so a bounded
    # sweep can never be read as a finished one — the same reason `run_backfill`
    # reports `eligible_total` beside `candidates`.
    report["remaining_after_batch"] = max(0, eligible - applied)

    # #2722: the archive walk, after the population batch has committed, and
    # isolated from it — a walk that fails must not take the batch's report or
    # writes with it, and must not read as green either.
    if archive_walk and apply:
        try:
            walk = await run_archive_settlements(
                session_maker=session_maker or default_session_maker(),
                client_factory=client_factory or KalshiAPIService,
                concurrency=concurrency,
            )
        except Exception as exc:  # noqa: BLE001 — reported, never swallowed
            walk = {
                "terminal": "failed",
                "terminal_reason": f"{type(exc).__name__}: {str(exc)[:200]}",
            }
        report["archive_walk"] = walk
        # A walk that failed, or that left rows owed because the run ran out
        # (a 429, a spent page budget), is not a finished night.
        walk_terminal = walk.get("terminal")
        if walk_terminal in ("failed", "partial") and report["terminal"] == "complete":
            report["terminal"] = "partial"
            report["terminal_reason"] = (
                f"population batch complete; archive walk {walk_terminal}: "
                f"{walk.get('terminal_reason')}"
            )

    # #12512, isolated for the walk's reason: its failure is reported, and costs
    # the batch neither its writes nor its report.
    if withdraw_forgotten and apply:
        maker = session_maker or default_session_maker()
        try:
            report["unheld_awards"] = await withdraw_unheld_awards(maker)
            forgotten = await run_forgotten_rows(
                session_maker=maker,
                client_factory=client_factory or KalshiAPIService,
                concurrency=concurrency,
            )
        except Exception as exc:  # noqa: BLE001 — reported, never swallowed
            forgotten = {
                "terminal": "failed",
                "terminal_reason": f"{type(exc).__name__}: {str(exc)[:200]}",
            }
        report["forgotten_rows"] = forgotten
        if forgotten["terminal"] != "complete" and report["terminal"] == "complete":
            report["terminal"] = "partial"
            report["terminal_reason"] = (
                f"population batch complete; forgotten rows "
                f"{forgotten['terminal']}: {forgotten['terminal_reason']}"
            )
    return report


# ---------------------------------------------------------------------------
# The archive walk — #2722
# ---------------------------------------------------------------------------

#: Every open Kalshi row, by id. No provisional-date screen and no retention
#: floor: the cohort is "the venue settled it and archived its legs", which no
#: date column we hold can select (the nine specimens carry resolution dates
#: from 2026-11 to 2027-11), and the archive answers at any age.
ARCHIVE_WALK_SELECT_SQL = """
    SELECT id, external_id, resolution_date, commence_time, market_tier
    FROM futures_markets
    WHERE source = 'kalshi'
      AND status = 'open'
      AND external_id IS NOT NULL
      AND id > :after_id
    ORDER BY id
    LIMIT :limit
"""

ARCHIVE_WALK_CURSOR_KEY = "bainluck:kalshi_resolution_sweep:archive_walk_after_id:v1"
ARCHIVE_WALK_CURSOR_TTL_S = SWEEP_CURSOR_TTL_S


def next_archive_walk_cursor(rows: list, owed_tickers: set, limit: int) -> int:
    """The ``after_id`` the next walk starts from.

    OWED FIRST, ALWAYS. The cursor stops just before the FIRST row this walk
    left owed because the RUN ran out (a 429, a spent budget), so no such row
    waits a whole cycle — and that holds on a short batch too. CERT-4137: when
    the short-batch wrap came first, a population whose head held enough
    multi-page events to spend the page budget wrapped to 0 every night with
    its owed tail unread, so the rows behind the head were never asked.

    Only with nothing owed does the cursor move on: past the batch, or — on a
    short batch, the end of the population — back to the head.

    A malformed listing, an error or a listing still going at the page bound is
    not rewound to: one permanently bad event must not pin the walk to the same
    batch every night. Those rows are asked again next cycle.

    PROGRESS. Every row before the first owed one was answered, so a run
    advances past all of them. A run advances by ZERO only when its first row
    is owed: a 429 on that read (the venue asked us to wait; re-asking the same
    row next night is the point), or — not ruled out, since rows are admitted
    to the page budget roughly but not strictly in id order — a budget spent by
    later rows while the first row's own live read was still outstanding.
    """
    for row in rows:
        if row[1] in owed_tickers:
            return int(row[0]) - 1
    if len(rows) < limit:
        return 0
    return int(rows[-1][0])


async def _read_walk_cursor() -> Optional[int]:
    try:
        from app.tasks.redis_state import get_async_redis_client

        raw = await get_async_redis_client().get(ARCHIVE_WALK_CURSOR_KEY)
    except Exception:
        return None
    try:
        return max(0, int(raw)) if raw is not None else 0
    except (TypeError, ValueError):
        return 0


async def _write_walk_cursor(after_id: int) -> bool:
    try:
        from app.tasks.redis_state import get_async_redis_client

        await get_async_redis_client().set(
            ARCHIVE_WALK_CURSOR_KEY, str(int(after_id)), ex=ARCHIVE_WALK_CURSOR_TTL_S
        )
        return True
    except Exception:
        return False


# ACTIVATION — reserved, and not performed by deploying this code.
#
# The walk is a historical write: `UPDATE_SQL` moves status, settled_at and the
# venue dates on every open Kalshi row the archive proves settled, ~1,000 rows
# read a night across a population with no retention floor — not just the nine
# reviewed specimens. `UPDATE_SQL` keys on `id` alone and the walk captures no
# before-image, so a wrong write has no row-version-safe undo. That is a
# stored-value change over an unreviewed cohort, which #2722's directive
# reserves for a separate, reviewed step (no production apply granted).
#
# So `run_sweep(archive_walk=False)` is the default and the beat
# (`sweep_kalshi_resolution_window`) does not pass it: nothing calls this
# function in production. Activation is its own reviewed change, and must bring
# with it (a) a before-image of every row it writes, (b) a restore that puts a
# row back only if it still carries the walk's own write (status and the
# `updated_at` it stamped), (c) a first run pinned to the reviewed ids with an
# immediate exact-id readback, and only then (d) the beat flag.
async def run_archive_settlements(
    *,
    session_maker: Callable,
    client_factory: Callable[[], object],
    limit: int = ARCHIVE_WALK_BATCH,
    archive_requests: int = ARCHIVE_REQUESTS_PER_RUN,
    concurrency: int = SWEEP_CONCURRENCY,
    after_id: Optional[int] = None,
    now: Optional[datetime] = None,
) -> dict:
    """One batch of the archive walk: select by keyset, read, write what the archive proved.

    The read and write are :func:`run_backfill`'s, byte for byte, with the
    archive read on and ``archive_only`` set. ``after_id`` pins a run (a probe);
    by default the walk resumes from :data:`ARCHIVE_WALK_CURSOR_KEY`. An
    unreadable cursor restarts at the head — a bounded re-read, never a skip.
    """
    pinned = after_id is not None
    start = max(0, int(after_id)) if pinned else (await _read_walk_cursor() or 0)
    async with session_maker() as session:
        rows = (
            await session.execute(
                text(ARCHIVE_WALK_SELECT_SQL), {"after_id": start, "limit": limit}
            )
        ).all()
    rows = [tuple(r) for r in rows]

    report = await run_backfill(
        session_maker=session_maker,
        client_factory=client_factory,
        apply=True,
        concurrency=concurrency,
        now=now,
        rows=rows,
        archive_requests=archive_requests,
        archive_only=True,
    )
    nxt = next_archive_walk_cursor(
        rows, set(report.get("archive_owed_tickers") or []), limit
    )
    persisted = True if pinned else await _write_walk_cursor(nxt)

    stats = report.get("stats") or {}
    owed = report.get("archive_owed_tickers") or []
    report["after_id"] = start
    report["next_after_id"] = nxt
    report["cycle_wrapped"] = nxt == 0
    report["cursor_persisted"] = persisted
    if not persisted:
        report["terminal"] = "failed"
        report["terminal_reason"] = (
            f"walk cursor not persisted — the next walk repeats after_id {start}"
        )
    elif rows and (
        int(stats.get("errors") or 0) - int(stats.get("archive_rate_limited") or 0)
    ) >= len(rows):
        # A 429-owed row is counted in `errors` but was never refused by the
        # venue — most were never asked. Only real refusals make an outage.
        report["terminal"] = "failed"
        report["terminal_reason"] = f"all {len(rows)} walked rows errored at the venue"
    elif owed:
        # Debt this run could not pay. Not `complete`: rows the venue may well
        # have settled were never asked, and the next walk starts at them.
        report["terminal"] = "partial"
        report["terminal_reason"] = (
            f"{len(owed)} rows owed — "
            + (
                f"archive 429 ({stats.get('archive_rate_limit_stop')})"
                if stats.get("archive_rate_limit_stop")
                else f"archive page budget spent ({stats.get('archive_requests')} pages)"
            )
            + f"; the next walk resumes at after_id {nxt}"
        )
    else:
        report["terminal"] = "complete"
    return report


# ---------------------------------------------------------------------------
# The rows the venue no longer knows — #12512
# ---------------------------------------------------------------------------
#
# "Most viewed series on Tubi (April 17 - 23, 2026)?" closed on Apr 25 and still
# read as open in December. Nothing could close it: `SELECT_SQL` skips every row
# behind the retention floor, the poll lists open events only, and a stored date
# is not a Kalshi result (#11947).
#
# Behind that floor the venue can still say one thing: it has no market for this
# event. Beside a close date that old and a month without the poll seeing it, that
# proves the market is no longer offered. It does not prove who won. So the row
# becomes `withdrawn` (#1541: "This market is no longer offered."), never
# `resolved`: no result, no grade, no settlement time, nothing on the accuracy page.
#
# A BLOCKED VENUE ALSO ANSWERS 200 WITH NO MARKETS (#8022, Sep 22: 727 of 727, a
# listed control among them). So markets the poll has just seen offered are read
# before and after the batch, and if none of them comes back with a market nothing
# is withdrawn. A wrong withdrawal also undoes itself: the poll writes `open` on
# every event the venue offers.

#: Days the open-market poll must not have seen a row. It rotates through every
#: listed event, oldest first (#9543), so a month of silence is not a slow beat.
FORGOTTEN_QUIET_DAYS = 30

#: Venue reads one night may spend here, and rows either rule may withdraw.
FORGOTTEN_BATCH_LIMIT = 300

#: No leg won, and no leg was graded a loss. A lost Yes is a result too: "no longer
#: offered" over a known No would take it away from the reader.
NO_LEG_HAS_A_RESULT_SQL = f"""NOT EXISTS (
          SELECT 1 FROM futures_outcomes fo
           WHERE fo.market_id = futures_markets.id
             AND (fo.is_winner OR fo.resolution_source <> '{RETRACTION_SOURCE}'))"""

FORGOTTEN_SELECT_SQL = f"""
    SELECT id, external_id, resolution_date, commence_time, market_tier, updated_at
    FROM futures_markets
    WHERE source = 'kalshi'
      AND status = 'open'
      AND external_id IS NOT NULL
      AND event_id IS NULL
      AND commence_time < :purge_floor
      AND updated_at < :quiet_floor
      AND {NO_LEG_HAS_A_RESULT_SQL}
    ORDER BY (id + CAST(:night AS INTEGER)) % 7, updated_at, id
    LIMIT :limit
"""

#: `volume_updated_at` on a Kalshi row is the open-market poll's own stamp: it saw
#: the venue offering this event within the day.
FORGOTTEN_CONTROL_SQL = """
    SELECT external_id
    FROM futures_markets
    WHERE source = 'kalshi'
      AND status = 'open'
      AND external_id IS NOT NULL
      AND volume_updated_at >= :seen_since
    ORDER BY volume_updated_at DESC
    LIMIT 3
"""

#: The venue still lists it and has not settled it. Asking the venue is nobody looking
#: at the price, and a page hides a months-old number only while `updated_at` is old
#: (#8011). So the stamp goes back to what the poll left, and the order above rotates
#: by the night, because these rows stay in the selection.
FORGOTTEN_RESTAMP_SQL = """
    UPDATE futures_markets
    SET updated_at = :seen
    WHERE id = :id AND status = 'open'
"""

#: Asked again at the write: a grade can land while the venue is being read.
FORGOTTEN_UPDATE_SQL = f"""
    UPDATE futures_markets
    SET status = 'withdrawn', updated_at = :updated_at
    WHERE id = :id AND status = 'open'
      AND {NO_LEG_HAS_A_RESULT_SQL}
"""


async def _venue_lists_any(client_factory: Callable[[], object], tickers: list) -> bool:
    """Does the venue return a market for at least one event it is offering?"""
    client = client_factory()
    try:
        events = await asyncio.gather(
            *(client.get_event(t, with_nested_markets=True) for t in tickers),
            return_exceptions=True,  # an unanswered control proves nothing
        )
    finally:
        await client.close()
    return any(isinstance(event, dict) and event.get("markets") for event in events)


async def run_forgotten_rows(
    *,
    session_maker: Callable,
    client_factory: Callable[[], object],
    limit: int = FORGOTTEN_BATCH_LIMIT,
    concurrency: int = SWEEP_CONCURRENCY,
    now: datetime | None = None,
) -> dict:
    """Withdraw open rows long past their close that the venue has no market for.

    The reads and every other write are :func:`run_backfill`'s: a row the venue
    still has legs for gets its dates and status there. While it stays open it also
    keeps its old stamp. An event read that errored is left as it was.
    """
    now = now or datetime.now(timezone.utc)
    async with session_maker() as session:
        rows = [
            tuple(r)
            for r in (
                await session.execute(
                    text(FORGOTTEN_SELECT_SQL),
                    {
                        "purge_floor": now - timedelta(days=PROVABLY_PURGED_AGE_DAYS),
                        "quiet_floor": now - timedelta(days=FORGOTTEN_QUIET_DAYS),
                        "night": now.toordinal(),
                        "limit": limit,
                    },
                )
            ).all()
        ]
        controls = [
            r[0]
            for r in (
                await session.execute(
                    text(FORGOTTEN_CONTROL_SQL),
                    {"seen_since": now - timedelta(days=1)},
                )
            ).all()
        ]
    if not rows:
        return {"terminal": "complete", "candidates": 0, "withdrawn": []}

    answering = await _venue_lists_any(client_factory, controls)
    if answering:
        report = await run_backfill(
            session_maker=session_maker,
            client_factory=client_factory,
            apply=True,
            concurrency=concurrency,
            now=now,
            rows=[r[:5] for r in rows],
        )
        async with session_maker() as session:
            for row in rows:
                await session.execute(
                    text(FORGOTTEN_RESTAMP_SQL), {"id": row[0], "seen": row[5]}
                )
            await session.commit()
        answering = await _venue_lists_any(client_factory, controls)
    if not answering:
        return {
            "terminal": "partial",
            "terminal_reason": "the venue returned no market for any offered control",
            "candidates": len(rows),
            "withdrawn": [],
        }

    unlisted = set(report["unconfirmed_tickers"])
    withdrawn = []
    async with session_maker() as session:
        for row in (r for r in rows if r[1] in unlisted):
            done = await session.execute(
                text(FORGOTTEN_UPDATE_SQL), {"id": row[0], "updated_at": now}
            )
            if done.rowcount:
                withdrawn.append(row[1])
        await session.commit()
    return {
        "terminal": "complete",
        "candidates": len(rows),
        "withdrawn": withdrawn,
        "errors": report["stats"]["errors"],
    }


# ---------------------------------------------------------------------------
# An award nobody has won yet — #11334
# ---------------------------------------------------------------------------
#
# "Oscar Winner: Best Makeup and Hairstyling" read "This market has been settled"
# with "Result unavailable" on every row, months before the ceremony. The venue had
# closed that one listing, and the poll stores an event whose legs are all closed as
# `resolved`. While our calendar puts the ceremony ahead and the venue gave no leg a
# result, that is a listing no longer offered, not an award decided. Settled lists
# and the ceremony's own page then drop it, and the category's other listing stays.
#
# "GAVE NO RESULT" IS THE RETRACTION MARK ON EVERY LEG, NEVER A BLANK. Nominations
# are settled weeks before the ceremony too, and for its first half hour such a market
# is `resolved` with blank legs: the winner job has not asked yet, and it reads
# `resolved` rows only, so withdrawing one here would lose its winner for good. A
# withdrawn listing still goes to that job (its #7000 band), and a winner named later
# settles it.

EVERY_LEG_IS_MARKED_NO_RESULT_SQL = f"""EXISTS (
          SELECT 1 FROM futures_outcomes fo
           WHERE fo.market_id = futures_markets.id)
      AND NOT EXISTS (
          SELECT 1 FROM futures_outcomes fo
           WHERE fo.market_id = futures_markets.id
             AND (fo.is_winner
                  OR COALESCE(fo.resolution_source, '') <> '{RETRACTION_SOURCE}'))"""

UNHELD_AWARD_SELECT_SQL = f"""
    SELECT external_id, id, resolution_date
    FROM futures_markets
    WHERE source = 'kalshi'
      AND status = 'resolved'
      AND ({" OR ".join(f"external_id LIKE '%{c.ticker}%'" for c in CEREMONIES.values())})
      AND {EVERY_LEG_IS_MARKED_NO_RESULT_SQL}
"""

UNHELD_AWARD_UPDATE_SQL = f"""
    UPDATE futures_markets
    SET status = 'withdrawn', settled_at = NULL, updated_at = :updated_at
    WHERE id = :id AND status = 'resolved'
      AND {EVERY_LEG_IS_MARKED_NO_RESULT_SQL}
"""


async def withdraw_unheld_awards(
    session_maker: Callable, *, now: datetime | None = None
) -> list:
    """Withdraw award listings stored as settled before their ceremony, by ticker."""
    now = now or datetime.now(timezone.utc)
    async with session_maker() as session:
        rows = (await session.execute(text(UNHELD_AWARD_SELECT_SQL))).all()
        early = [(r.id, r.external_id) for r in rows if ceremony_still_ahead(r, now)]
        # The night's cap, as above. A withdrawn row leaves the selection, so the
        # rest go the next night.
        withdrawn = []
        for market_id, ticker in early[:FORGOTTEN_BATCH_LIMIT]:
            done = await session.execute(
                text(UNHELD_AWARD_UPDATE_SQL), {"id": market_id, "updated_at": now}
            )
            if done.rowcount:
                withdrawn.append(ticker)
        await session.commit()
    return withdrawn


async def run_recent_finals(
    *,
    limit: int = RECENT_FINAL_BATCH_LIMIT,
    concurrency: int = SWEEP_CONCURRENCY,
    apply: bool = True,
    window_hours: int = RECENT_FINAL_WINDOW_HOURS,
    live_window_hours: int = LIVE_EVENT_WINDOW_HOURS,
    suspended_window_hours: int = SUSPENDED_EVENT_WINDOW_HOURS,
    stale_touch_minutes: int = LIVE_STALE_TOUCH_MINUTES,
    frozen_gap: float = FROZEN_BOOK_GAP,
    session_maker: Optional[Callable] = None,
    client_factory: Optional[Callable[[], object]] = None,
    now: Optional[datetime] = None,
) -> dict:
    """The EVENT-DRIVEN arm — #4655. Reach a finished game's tickers in minutes.

    THE DEFECT THIS EXISTS FOR, measured on production 2026-09-10. Kalshi
    settled all 842 markets across the NFL opener's 61 event tickers at
    03:28:38Z, two minutes after our own event went `completed` at 03:26:32Z.
    Two hours later all 61 of our rows still read `status='open'` with
    `settled_at` NULL, so a finished game kept serving a live-looking price.
    Repo-wide at that moment: 1,181 Kalshi rows held `open` past a passed
    `commence_time` over six hours, 737 over a day, 267 over a week.

    WHY NEITHER EXISTING ARM REACHES THEM, and why this is not a tuning problem:

    * ``backfill_kalshi_settled`` runs 4x daily on the ``background`` queue and
      was hard-killed on its 05:00Z run (0 successes, ``health: critical``).
    * ``sweep_kalshi_resolution_window`` is a POPULATION sweep — 500 rows a night
      against 12,244 eligible, a ~24-night cycle. Worse than slow, it is ordered
      ``updated_at ASC``, which puts a game that just finished LAST: it was being
      polled until minutes ago, so it carries the newest stamp in the population.

    Both are sweeps over a population. Neither is keyed on the event, so neither
    can have a bound measured in minutes. This one is keyed on the event and its
    bound is the beat period.

    AND THE LIVE ARM — #5024. Kalshi markets ``can_close_early``, so a question
    can be decided while the game is still being played: SF@LAR's First Touchdown
    was finalized ``result='yes'`` at 01:22:33Z and our row still read ``open`` at
    02:32Z, mid-second-quarter, drawing a 26-rung ladder that summed to 124%.
    Keyed on ``completed_at``, this arm could not reach that row until the whistle;
    41 of the 48 live rows carrying an empty book at 02:5xZ were already decided
    at the venue. The selection now admits live events too, screened by the empty
    book so a normally-trading market is never asked about, and ordered so a
    finished game still takes the batch first.

    AND THE LIVE ARM'S SECOND REACH — #5024 again, because the empty book
    ARRIVES LATE. Measured end to end on production during Raiders@Chargers,
    2026-09-20, with every stamp read rather than inferred:

    * 21:27:47Z — Kalshi closes Tre Tucker's leg, ``result='yes'``. The first
      touchdown is a fact, and the play feed at the top of our own page says so.
    * 22:07:46Z — the last of the 26 legs finalizes. From here
      ``derive_venue_settlement`` would answer ``settled_past_dormant_legs`` the
      moment it were asked.
    * 22:15Z — our row still reads ``status='open'``. NOT ONE of its 26 legs
      carries the empty book (Tucker: ``0.0200 / 0.3300`` beside a stored 0.99,
      the last two-sided quote from before the close), so the screen above does
      not select it. The page draws the 26-rung ladder #5024 was filed for,
      summing to 189% — and three cards below it, ``1st Las Vegas Touchdown``
      prints ``Tre Tucker — Won``. Same fact, same screen, two answers.
    * 22:30:00Z — the empty book has by now been written, the existing screen
      selects the row and it flips ``resolved``. 22 minutes after the venue
      finished, 62 minutes after the question was decided.

    🔴 SO THE FIRST READING OF THIS DEFECT WAS WRONG AND IS RECORDED AS WRONG:
    "Kalshi omits ``yes_bid``/``yes_ask`` from a finalized market on both doors,
    therefore no poll can ever write the 0/1" is FALSE. The doors do omit them —
    that part is a real venue read — but our poller writes the empty book for an
    absent quote anyway, just tens of minutes later. This arm is therefore not
    unreachable, it is LATE, against #4655's own 30-minute bar. The correction
    matters because the fix it argues for is the same but the claim it makes for
    it is much smaller, and a docstring that overstates its case is how the next
    reader gets misled.

    The second screen is therefore not another reading of the price but a reading
    of the POLLER: a market the venue has stopped serving stops being touched,
    and the touch age tracks the venue's own ``close_time`` to the poll cadence
    on every all-terminal row measured. At 22:34Z it took 31 rows the empty book
    had not yet reached; the ten of the sixteen sampled that the venue called
    all-terminal had been decided for 14 to 20 minutes and were still open. See
    :data:`LIVE_STALE_TOUCH_MINUTES` for that table, the cadence measurement, the
    two precision samples and their control, and why the suspended arm's
    frozen-book predicate was measured on this population (25%) and refused
    rather than reused.

    AND THE SUSPENDED ARM — #5596. Both arms above key on our own event reaching
    `completed` or `live`, and a `suspended` event reaches neither, ever. Over
    #5596's entire Kalshi population (51 markets / 114 legs, 114/114 `finalized`
    at the venue on 2026-09-14 05:16Z) the linked events read `suspended` or
    `scheduled` with `completed_at` NULL, so both arms select ZERO of them and the
    rows sat `status='open'` serving a played J-League game as `Tie 99%` over a
    book naming the other side. Screened by the two freeze signatures — #5024's
    empty book, or a two-sided book that contradicts its own stored probability by
    more than `FROZEN_BOOK_GAP` — at a measured 87% precision, and leashed to
    `SUSPENDED_EVENT_WINDOW_HOURS` because nothing else would ever retire a stuck
    event from the band.

    WHAT IT DOES NOT DO. It writes no grade — never ``is_winner``, never a price.
    That constraint is CAL-P061's and #1852's and it is inherited unchanged,
    because it belongs to the shared write (``UPDATE_SQL``) rather than to any
    one caller. This arm changes only WHICH rows reach that write and HOW SOON.
    So this ship makes the market stop claiming to be open; the VERDICT the
    reader sees is a separate write on a separate rung, and #5024 stays open for
    it.

    WHAT THIS ARM DELIBERATELY DOES NOT REACH — #7035. All three selections here
    open with ``fm.status = 'open'``. A POSTPONED fixture has usually already
    been closed by one of them, so it reads ``resolved`` while its event stays
    ``suspended`` and no leg is graded. Those rows are past every screen in this
    statement, and they belong to :func:`run_resolved_voids`, which is a separate
    task on a slower beat for the reasons written there — chiefly that this one
    carries a 30-minute bar and must not spend it explaining postponements.
    """
    now = now or datetime.now(timezone.utc)
    final_floor = now - timedelta(hours=window_hours)
    live_floor = now - timedelta(hours=live_window_hours)
    suspended_floor = now - timedelta(hours=suspended_window_hours)
    stale_touch_floor = now - timedelta(minutes=stale_touch_minutes)
    maker = session_maker or default_session_maker()

    async with maker() as session:
        rows = (
            await session.execute(
                text(RECENT_FINAL_SELECT_SQL),
                {
                    "final_floor": final_floor,
                    "live_floor": live_floor,
                    "suspended_floor": suspended_floor,
                    "stale_touch_floor": stale_touch_floor,
                    "frozen_gap": frozen_gap,
                    "limit": limit,
                },
            )
        ).all()

    report = await run_backfill(
        session_maker=maker,
        client_factory=client_factory or KalshiAPIService,
        apply=apply,
        concurrency=concurrency,
        now=now,
        rows=rows,
    )

    stats = report.get("stats") or {}
    candidates = int(stats.get("candidates") or 0)
    settled = int(stats.get("venue_settled") or 0)
    errors = int(stats.get("errors") or 0)

    report["selection"] = "recent_finals"
    report["window_hours"] = window_hours
    report["final_floor"] = final_floor.isoformat()
    report["live_window_hours"] = live_window_hours
    report["live_floor"] = live_floor.isoformat()
    report["suspended_window_hours"] = suspended_window_hours
    report["suspended_floor"] = suspended_floor.isoformat()
    report["stale_touch_minutes"] = stale_touch_minutes
    report["stale_touch_floor"] = stale_touch_floor.isoformat()
    report["frozen_gap"] = frozen_gap
    report["batch_limit"] = limit
    # A full batch means finals are arriving faster than one run drains them, so
    # the NEXT run still has a backlog and the 30-minute bar is at risk. Named on
    # the summary rather than inferred, so it is visible without re-deriving it.
    report["batch_saturated"] = candidates >= limit

    # The terminal is the same three-way contract `run_sweep` uses (#1515) — an
    # invocation that returned is not proof of work — but the SUCCESS SIGNAL is
    # `venue_settled`, NOT `writes_applied`, and the difference is this arm's
    # whole point.
    #
    # Found by running it. A leg whose game is over but whose venue has not
    # finalized it still produces a write: the derivation re-derives the same
    # backstop date off the venue's `close_time` and returns a row, so
    # `writes_applied` reads 1 and the population sweep's rule would grade the
    # run `complete`. It refreshed a date. The row is still `status='open'` and
    # the reader is still looking at a live price on a finished game — the exact
    # defect #4655 exists for, graded GREEN from inside the fix.
    #
    # For the population sweep a date write IS progress, so its rule is right
    # for it. For this arm the job is closing the row, so `venue_settled == 0`
    # over a non-empty batch is `partial`: honest, self-limiting (a leg leaves
    # the six-hour window on its own), and exactly the signal that says "there
    # are finished games we have not been able to close yet".
    if candidates and errors >= candidates:
        report["terminal"] = "failed"
        report["terminal_reason"] = (
            f"all {candidates} legs of recently-final events errored at the venue"
        )
    elif candidates and settled == 0:
        report["terminal"] = "partial"
        report["terminal_reason"] = (
            f"{candidates} legs of recently-final events selected, 0 confirmed "
            f"settled at the venue ({stats.get('unresolvable_at_venue')} "
            "unresolvable). Every one of them still reads `open`. Expected while "
            "a game is over and the venue has not finalized it yet; the next run "
            "re-asks, and a leg leaves this selection only when the venue "
            "confirms it."
        )
    else:
        report["terminal"] = "complete"
    return report


async def _retire_rows_the_venue_voided(maker, now) -> dict:
    """Spend the fact the capture just wrote — #7035, CERT-3326's repair.

    THE CONSUMER, AND WITHOUT IT THE CAPTURE IS A COLUMN RATHER THAN A SHIP.
    CERT-3326 blocked the capture-only presentation on exactly this: "the SHA
    has no runtime consumer of that fact … event 15312871 therefore remains
    suspended/served and its card still says 'No result reported'." This is the
    line that closes `capture → retirement`; the route exclusion at the far end
    already refuses :data:`UNREACHABLE_SUSPENDED_TERMINAL` and is guarded.

    🔴 IT IS CALLED ON BOTH OF `run_resolved_voids`'S PATHS, INCLUDING THE
    DRAINED ONE, AND THAT IS THE WHOLE DIFFERENCE BETWEEN A SHIP AND AN ARM THAT
    WORKS FOR FOUR HOURS. The capture's own sizing says the standing 489-row
    band drains in ~4 hours at 60 a run, after which `rows` is empty on every
    subsequent beat forever — that is the intended steady state, not a fault.
    Hung off the write path only, this consumer would then never run again,
    while the rows it exists to retire are precisely the ones already stamped.
    The two halves keep different clocks on purpose: a stamp is written once,
    and the row it describes may not become retirable until the retirement
    floor passes it, hours later. So the retirement re-screens the table every
    beat and is deliberately independent of whether this beat stamped anything.

    Its own session, and the `async with` is what commits (the same contract
    `_transition_event_statuses_impl` documents at its own close). Kept separate
    from the capture's sessions so a retirement can never widen a venue-write
    transaction, and so a failure here cannot roll back a stamp that was correct.
    """
    from app.tasks.espn_sync import (
        _retire_venue_voided_suspended_rows,
        unreachable_suspended_floor,
    )

    async with maker() as session:
        return await _retire_venue_voided_suspended_rows(
            session, now, unreachable_suspended_floor()
        )


async def run_resolved_voids(
    *,
    limit: int = RESOLVED_VOID_BATCH_LIMIT,
    concurrency: int = SWEEP_CONCURRENCY,
    apply: bool = True,
    suspended_window_hours: int = SUSPENDED_EVENT_WINDOW_HOURS,
    session_maker: Optional[Callable] = None,
    client_factory: Optional[Callable[[], object]] = None,
    now: Optional[datetime] = None,
) -> dict:
    """The ALREADY-RESOLVED void arm — #7035, CERT-3324's required repair.

    THE REACHABILITY FAILURE THIS EXISTS FOR. Every selection in this module
    opens with ``fm.status = 'open'`` — that screen IS the drain and it is right
    for all three arms of :func:`run_recent_finals`. But a POSTPONED fixture has
    usually already been closed by one of them: measured on production
    2026-09-23 04:2xZ, all four Levante–Bilbao families (market ids 60481773,
    60636796, 60636798, 60636800, event 15312871) read ``status='resolved'`` with
    ``settled_at`` set, on an event still ``suspended``, every leg ungraded, and
    ``venue_voided`` NULL. The sweep recorded that the venue was finished and
    never recorded that it had named no outcome, so the page can only say "No
    result reported" — and no batch size or cadence reaches those rows, because
    the capture ran on a population its own selection excluded. CERT-3324
    blocked the first presentation of #7035 for exactly this, and was right to.

    🔴 A SEPARATE TASK, NOT A PHASE OF :func:`run_recent_finals`, and the first
    attempt at this repair WAS that phase. Two reasons it was withdrawn:

    * that beat carries #4655's 30-minute bar, and hanging up to
      :data:`RESOLVED_VOID_BATCH_LIMIT` extra venue reads off it makes this arm
      a latency risk to a promise it has nothing to do with. Explaining a
      postponement is not urgent; closing a finished game is;
    * it selects the OPPOSITE ``status`` and writes under a different policy
      (``void_capture_only``), so the two share a name and nothing else.

    Composed, it also broke six guards belonging to #5024, #4655 and #5596 —
    their session doubles answer any statement with one canned batch, so the
    second selection re-served the same specimen and the venue was asked twice.
    Loosening three other ships' guards to fit this one in would have been the
    wrong repair for the right complaint.

    WHAT IT WRITES: one fact, and never a grade. ``venue_voided`` when the venue
    settled the event and declined to grade it; ``venue_void_checked_at`` when it
    settled and DID grade it, so a refusal is as durable as a finding (10 of 14
    sampled rows are graded, and an unrecorded refusal is re-asked forever). A
    venue that has NOT finished is stamped with neither and is asked again.
    """
    now = now or datetime.now(timezone.utc)
    suspended_floor = now - timedelta(hours=suspended_window_hours)
    maker = session_maker or default_session_maker()

    async with maker() as session:
        rows = (
            await session.execute(
                text(RESOLVED_VOID_SELECT_SQL),
                {"suspended_floor": suspended_floor, "limit": limit},
            )
        ).all()

    if not rows:
        # A selection that matched nothing is the DRAINED steady state here, and
        # it is the expected reading most of the time — but it is reported as a
        # shape rather than an absence, because "the band is empty" and "the
        # query never ran" must not look the same to a reader (gotcha #53).
        #
        # THE RETIREMENT STILL RUNS ON THIS PATH. Nothing new to stamp is the
        # normal state within hours of the band draining, and it says nothing
        # about whether an already-stamped row has become retirable since. See
        # `_retire_rows_the_venue_voided`.
        drained = {
            "selection": "resolved_void",
            "mode": "APPLY" if apply else "DRY_RUN",
            "measured_at": now.isoformat(),
            "batch_limit": limit,
            "suspended_floor": suspended_floor.isoformat(),
            "candidates": 0,
            "venue_voided": 0,
            "void_refused_graded": 0,
            "void_writes_applied": 0,
            "void_checked_writes_applied": 0,
            "venue_voided_samples": [],
            "terminal": "complete",
            "terminal_reason": (
                "no already-resolved candidates in the band: every postponed "
                "fixture inside "
                f"{suspended_window_hours}h has already been asked about once. "
                "This is the drained steady state, not a failure."
            ),
        }
        drained.update(await _retire_rows_the_venue_voided(maker, now))
        return drained

    sub = await run_backfill(
        session_maker=maker,
        client_factory=client_factory or KalshiAPIService,
        apply=apply,
        concurrency=concurrency,
        now=now,
        rows=rows,
        void_capture_only=True,
    )
    stats = sub.get("stats") or {}
    candidates = int(stats.get("candidates") or 0)
    errors = int(stats.get("errors") or 0)
    report = {
        "selection": "resolved_void",
        "mode": "APPLY" if apply else "DRY_RUN",
        "measured_at": now.isoformat(),
        "batch_limit": limit,
        "suspended_floor": suspended_floor.isoformat(),
        "candidates": int(stats.get("candidates") or 0),
        "venue_voided": int(stats.get("venue_voided") or 0),
        "void_refused_graded": int(stats.get("void_refused_graded") or 0),
        "void_refused_result_absent": int(stats.get("void_refused_result_absent") or 0),
        "errors": int(stats.get("errors") or 0),
        "void_writes_applied": int(stats.get("void_writes_applied") or 0),
        "void_checked_writes_applied": int(
            stats.get("void_checked_writes_applied") or 0
        ),
        # The settlement write is withheld from this population by construction.
        # Reported so the claim is checkable in the run report rather than only
        # in a docstring.
        "settlement_writes_applied": int(stats.get("writes_applied") or 0),
        "venue_voided_samples": sub.get("venue_voided_samples") or [],
    }

    # The same three-way contract the arms above use (#1515): an invocation that
    # returned is not proof of work. The SUCCESS SIGNAL here is that every
    # selected row got a durable answer — voided or checked — because a row that
    # gets neither is one this arm will ask about again next run, and a batch
    # made entirely of those is the jam CAL-P998 measured, not progress.
    answered = report["void_writes_applied"] + report["void_checked_writes_applied"]
    if candidates and errors >= candidates:
        report["terminal"] = "failed"
        report["terminal_reason"] = (
            f"all {candidates} already-resolved candidates errored at the venue"
        )
    elif candidates and apply and answered == 0:
        report["terminal"] = "partial"
        report["terminal_reason"] = (
            f"{candidates} already-resolved candidates asked, 0 given a durable "
            "answer. Every one of them is selected again next run. Expected only "
            "while the venue has not finished these events; a batch that stays "
            "here is not draining."
        )
    else:
        report["terminal"] = "complete"

    # AFTER the terminal verdict, and it does not change it. The terminal is a
    # statement about the VENUE half — did every selected row get a durable
    # answer — and a retirement pass that retires nothing is the normal reading
    # (a stamped row is only retirable once the floor passes it). Folding these
    # counters into that verdict would make a healthy capture read `partial`.
    report.update(await _retire_rows_the_venue_voided(maker, now))
    return report


# ---------------------------------------------------------------------------
# The venue's settled feed — #2722, the reach half (CERT-4117's repair)
# ---------------------------------------------------------------------------
#
# WHY A FOURTH ARM, AND WHY IT IS KEYED ON THE VENUE. :data:`UPDATE_SQL` already
# writes ``status='resolved'`` on the venue's word (PR #3308). What it lacked was
# a way to be HANDED the rows the venue finalised early. Every selection above
# starts from a fact in our own row — a provisional date, a finished game, a
# suspended fixture — and an early final changes no fact in our row. Its stored
# date is a real, future close (#2722: 10 of 49 settled events sampled at the
# venue, 2026-09-02), so it is converged, future-dated and ``open``, and nothing
# we hold says it is over.
#
# The first repair re-admitted those rows into the population sweep through a
# played-day ticker arm. CERT-4117 blocked it, correctly: the sweep resumes a
# rotating global cursor, so an admitted row can sit behind the saved offset for
# a whole cycle. Eligible in a rotation is not visited per cadence. That arm also
# reached only rows whose ticker names a played day, and left every undated
# early final (an awards market, a corporate event, a season prop) unreached.
#
# THE VENUE ALREADY PUBLISHES THE FACT. ``GET /markets?status=settled`` takes
# ``min_settled_ts`` / ``max_settled_ts`` on the market's own ``settlement_ts``,
# newest-first. Read live 2026-10-14 04:1xZ: both bounds are honoured (a
# 02:12–03:12Z window returned 03:02–03:10Z on its first page) and the non-combo
# volume is ~4,300 markets an hour, five pages. So this arm walks the settlement
# clock forward from a durable watermark, collects the EVENT tickers the venue
# settled in each window, and looks up our ``open`` rows by ``external_id``.
# A settled market cannot be missed by this arm for a reason in our row, because
# no field of our row is read to select it — not a date, not a ticker shape, not
# a cursor. That is the guard #2722's third acceptance line asks for:
# :data:`SETTLED_FEED_SELECT_SQL` has no date predicate at all.
#
# WHAT IT WRITES IS WHAT EVERY OTHER ARM WRITES. The matched rows go through
# :func:`run_backfill` as a supplied batch, so each event is re-read with its
# nested markets and :func:`derive_venue_settlement` still needs EVERY leg
# terminal before ``status`` moves. A market settling leg by leg is matched when
# its first leg settles, refused as partially settled, and matched again when
# its last leg's ``settlement_ts`` falls in a later window. Still no grade:
# ``is_winner``, prices and probabilities are #1852's rail, untouched here.
#
# TWO WALKS, AND THE HEAD GOES FIRST. A fresh state starts the HEAD walk one
# step behind the present and the BACKLOG walk at the venue's market-retention
# floor (:data:`SETTLED_FEED_BACKLOG_DAYS`; an older settlement is purged at the
# venue and no read can confirm it), bounded above by where the head began.
# Every run walks the head to the present before it spends anything on the
# backlog, so a question settled today is closed on the next beat even while
# weeks of history are still being walked behind it. The backlog's cost is
# venue PAGES: ~100,000 non-combo settlements a day (mostly hourly crypto and
# commodity ladders) is ~7,400 pages over the floor, ~60 runs at the page cap,
# about ten hours of beats, once.
#
# NOTHING THE VENUE SETTLED IS FORGOTTEN. A matched row whose event read
# errored is not a reason to hold the walk (one bad ticker would wedge it) and
# not a reason to drop the row (the venue settled it, so the row is owed a
# close). Its ticker goes on a durable, bounded OWED list that every run
# retries first, and the run reads `partial` while the list is not empty. A
# ticker leaves the list when its event read answers, or when its row is no
# longer ``open`` here. A full list stops the walks rather than drop an entry.
#
# AN ANSWER MUST CONFIRM THE LISTING, NOT MERELY ARRIVE (CERT-4118). The feed
# names a market settled once, in one window. A read that returns no event, no
# legs, or legs that do not yet show the listed market terminal proves nothing
# about it: an empty 200 is a response shape (gotcha #53), and `get_event`
# returns None after three swallowed failures as well as for a 404. Counting
# such a read as an answer would advance the watermark past the only listing
# the row will ever get. So it is owed exactly like an error, carrying the
# listed legs so the retry checks the same claim. The one exit that is not an
# answer is the venue's retention floor: once the listing window is older than
# :data:`PROVABLY_PURGED_AGE_DAYS` no read can confirm it, and the entry is
# RETIRED by name in the report — purged history, said as such, never a fresh
# uncertain read dropped as if it were absence.
#
# A LATE LISTING IS READ AGAIN, TWICE OVER. A RELIST walk re-reads every
# stamp until some read of it happened at least a beat period plus five
# minutes after the stamp, so a market the venue stamped settled before a beat
# but listed after it closes on the next beat; and a TRAIL walk re-reads every
# window in full a day behind the present, so a listing later than that is
# closed a day late, not never. The relist is its own walk with its own step
# and a durable CERTIFIED mark, not the head's first window: a burst that
# narrows the head's step cannot narrow the re-read (Root, PR #11024 comment
# 6161436168), and a re-read too big for one run resumes on the next from
# where it stopped, never shortened and never restarted.
#
# BOUNDED, each bound reported: pages per run, matched rows per run, owed rows
# retried per run, and the window per step. A window that will not fit inside
# a whole run halves and grows back after one that does, so a burst at the
# venue slows a walk instead of wedging it.

#: The feed's durable state, ONE JSON value for the reason
#: :data:`SWEEP_CURSOR_KEY` gives — a half-written state is a position that
#: skips silently. Keys: ``head``/``head_step``, ``relist``/``relist_step``
#: (``relist`` is the certified mark, :data:`SETTLED_FEED_OVERLAP_S`),
#: ``trail``/``trail_step``,
#: ``back``/``back_end``/``back_step`` (unix seconds), ``owed`` (event
#: tickers), and ``owed_meta``
#: (per owed ticker: ``since``, the end of the window that listed it, and
#: ``legs``, the market tickers listed settled there).
SETTLED_FEED_STATE_KEY = "bainluck:kalshi_settled_feed:state:v1"

#: Refreshed on every write, so it only lapses if the arm stops running for a
#: month, and then both walks restart, which is idempotent.
SETTLED_FEED_STATE_TTL_S = 60 * 60 * 24 * 30

#: How far back the backlog walk starts. The venue's market-retention floor,
#: READ, never retuned — the same constant the purge floor and the band use.
SETTLED_FEED_BACKLOG_DAYS = PROVABLY_PURGED_AGE_DAYS

#: The default window per step. ~1,100 non-combo markets at the measured rate,
#: so a step is one or two pages.
SETTLED_FEED_STEP_S = 15 * 60

#: The beat's period (``settle-kalshi-settled-feed``, ``3-59/10``).
SETTLED_FEED_BEAT_PERIOD_S = 10 * 60

#: How late a listing may be, past one whole beat period, and still close on
#: the first beat after it appears.
SETTLED_FEED_LISTING_ALLOWANCE_S = 5 * 60

#: How late a listing the RELIST walk is built to catch on its first beat.
#:
#: The head walks to the PRESENT, because CERT-4118 measured what holding the
#: newest five minutes back cost: a question settled at :19 was not read by the
#: :23 beat and closed at :33, fourteen minutes, past the ten-minute bar. The
#: reason for the hold is kept by re-reading instead of waiting: a market stamped
#: settled shortly before a run may not be listed yet, so the next run reads
#: behind the watermark again.
#:
#: The re-read is a WHOLE beat period plus the listing allowance, not five
#: minutes. Root's counterexample to five (PR #11024, 2026-10-14): stamped
#: 04:17, not listed when the 04:23 beat read to the present, listed at 04:24;
#: the 04:33 beat re-read only from 04:18 and the row was never read again. A
#: re-read of ``R`` catches any listing at most ``R`` late, on the first beat
#: after it lists, so fifteen minutes covers a listing that missed one beat
#: entirely and five minutes more. Re-reading is safe — a row closed the first
#: time is no longer ``open``.
#:
#: NEVER clamped to a step. 783d40ed62 clamped it to ``head_step``, which a
#: burst narrows and which is stored between runs, so a beat that ended on a
#: one-second step re-read one second (Root, PR #11024 comment 6161436168).
#:
#: THE INVARIANT, now carried by state instead of by a window width. The
#: relist keeps a durable CERTIFIED mark: every stamp below it has been read at
#: some moment at least ``R`` after the stamp, so no listing within the
#: allowance can still appear there. Each run re-reads ``[certified, head0]``
#: (``head0`` = the head when the run began; the head reads past it this run)
#: and then certifies up to ``min(reached, now - R)``. In the steady state that
#: is exactly ``[head0 - R, head0]``. A stamp ``s`` listed at ``L <= s + R`` is
#: below no certified mark at any beat before ``L`` (each such beat certified
#: at most its own time minus ``R``, which is before ``s``), so the first beat
#: at or after ``L`` reads it — unless the run's page or row budget stops the
#: relist first, and then the next beat resumes from the certified mark, which
#: still lies below ``s``. Re-reading is bounded by the run's budgets, never by
#: a narrower span, and advances every beat because ``now - R`` does.
SETTLED_FEED_OVERLAP_S = SETTLED_FEED_BEAT_PERIOD_S + SETTLED_FEED_LISTING_ALLOWANCE_S

#: How far behind the present the TRAIL walk re-reads every window once more.
#:
#: The relist's allowance is bounded, so a listing later than it would
#: otherwise be read never again. The trail is a second, full pass over the settlement
#: clock at a fixed lag: every window the head walked is read again in full a
#: day later, so a listing up to a day late is still closed, a day late rather
#: than never. Its cost is the head's own (~5 pages an hour, so about one page
#: a beat), and it walks before the backlog so the backlog's page appetite
#: cannot starve it. A listing more than a day late is not seen by this arm:
#: the one named limit, reported as such.
SETTLED_FEED_TRAIL_LAG_S = 24 * 60 * 60

#: The venue's page maximum.
SETTLED_FEED_PAGE_SIZE = 1000

#: Venue pages one run may read. ~0.5 s each sequential, so ~60 s at the cap,
#: against the beat's 240 s soft limit. Only the backlog walk ever reaches it.
SETTLED_FEED_MAX_PAGES = 120

#: Venue pages one run may re-ask after a 429, across the head and relist
#: walks together. Measured 2026-10-14 (#2722 comment 6165557468): the 09:13Z
#: beat met one 429 on its first head page and closed nothing for a whole
#: cadence, so an early final waited 11m04s. ``get_markets`` itself does not
#: retry, and stays that way for its other callers; the feed retries here.
SETTLED_FEED_429_RETRIES = 3

#: The longest single wait for a 429. A ``Retry-After`` longer than this is not
#: waited out: the window stays where it was and the next beat re-reads it.
SETTLED_FEED_429_MAX_WAIT_S = 10.0

#: All 429 waits in one run, together. With the retries' own reads (25 s read
#: timeout each) the worst case adds ~95 s against the beat's 240 s soft limit,
#: which only the backlog's page appetite otherwise approaches, and the backlog
#: is never given a retry.
SETTLED_FEED_429_WAIT_BUDGET_S = 20.0

#: The first wait when the venue sends no ``Retry-After``; it doubles per retry
#: of the same page (2, 4, 8 s: 14 s, inside the run's wait budget).
SETTLED_FEED_429_BACKOFF_S = 2.0

#: The walks that may spend the run's 429 retries. The head and the relist are
#: the ten-minute promise; the trail reads a day behind and the backlog is
#: history, so both stop at their first 429 and resume next beat without
#: spending a retry, or a request, that the next head window needs.
SETTLED_FEED_RETRYING_WALKS = ("head", "relist")

#: Our rows one run may send to the venue for the all-legs read, owed retries
#: included. At concurrency 6 this is ~15 s.
SETTLED_FEED_MAX_ROWS = 300

#: Owed tickers retried per run, oldest first. Small, so tickers that keep
#: erroring can never starve the head walk of its row budget.
SETTLED_FEED_OWED_RETRY_PER_RUN = 50

#: The owed list's ceiling. Reaching it stops the walks (the run reads
#: `partial`) rather than drop an obligation.
SETTLED_FEED_OWED_MAX = 500

#: Listed legs remembered per owed ticker. Any one leg still not terminal makes
#: a read stale, so a subset is a sound check; the cap bounds the stored state.
SETTLED_FEED_OWED_LEGS_MAX = 20

#: Our ``open`` rows whose event ticker the venue settled. No date, no ticker
#: shape, no cursor: membership is the venue's word and our status.
#: ``external_id`` is unique per source (``uq_futures_source_external``), so the
#: lookup is an index probe.
SETTLED_FEED_SELECT_SQL = """
    SELECT id, external_id, resolution_date, commence_time, market_tier
    FROM futures_markets
    WHERE source = 'kalshi'
      AND status = 'open'
      AND external_id IN :tickers
    ORDER BY id
"""

#: Tickers per lookup statement, so one step never builds an unbounded IN list.
SETTLED_FEED_LOOKUP_CHUNK = 500


@dataclass
class SettledWindow:
    """What the venue said it settled in one window, and whether we saw all of it."""

    event_tickers: set
    #: event ticker -> the market tickers listed settled in this window.
    settled_legs: dict = field(default_factory=dict)
    pages: int = 0
    markets: int = 0
    complete: bool = False
    error: Optional[str] = None
    refusal: Optional[str] = None


def _is_rate_limited(exc: BaseException) -> bool:
    """True only for an HTTP 429 the client raised with its response attached."""
    return getattr(getattr(exc, "response", None), "status_code", None) == 429


def _retry_after_s(exc: BaseException) -> Optional[float]:
    """The 429's ``Retry-After`` in seconds (delta or HTTP date), or None."""
    headers = getattr(getattr(exc, "response", None), "headers", None)
    raw = headers.get("Retry-After") if headers is not None else None
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(str(raw))
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


async def _settled_feed_sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


@dataclass
class RateLimitBudget:
    """One run's allowance for re-asking a settled-feed page that answered 429.

    Shared by every walk that is handed it, so the whole run is bounded by
    :data:`SETTLED_FEED_429_RETRIES` and :data:`SETTLED_FEED_429_WAIT_BUDGET_S`
    however many windows the head and relist walk.
    """

    retries_left: int = SETTLED_FEED_429_RETRIES
    wait_left_s: float = SETTLED_FEED_429_WAIT_BUDGET_S
    retried: int = 0
    waited_s: float = 0.0
    #: Why the last 429 was not retried, when one was not.
    refused: Optional[str] = None

    def take(self, exc: BaseException, attempt: int) -> Optional[float]:
        """The wait before re-asking, spent from the budget; None = do not retry."""
        if self.retries_left <= 0:
            self.refused = f"429 retries spent ({self.retried}/{SETTLED_FEED_429_RETRIES})"
            return None
        after = _retry_after_s(exc)
        if after is not None:
            # The venue named its wait. Asking sooner would only spend a request
            # on another 429, so a wait we cannot afford is not taken at all.
            if after > SETTLED_FEED_429_MAX_WAIT_S or after > self.wait_left_s:
                self.refused = (
                    f"Retry-After {after:g}s exceeds the run's 429 wait allowance "
                    f"({min(SETTLED_FEED_429_MAX_WAIT_S, self.wait_left_s):g}s)"
                )
                return None
            wait = after
        else:
            wait = min(
                SETTLED_FEED_429_BACKOFF_S * (2 ** attempt),
                SETTLED_FEED_429_MAX_WAIT_S,
                self.wait_left_s,
            )
            if wait <= 0:
                self.refused = f"429 wait budget spent ({self.waited_s:g}s)"
                return None
        self.retries_left -= 1
        self.wait_left_s -= wait
        self.retried += 1
        self.waited_s += wait
        return wait


async def fetch_settled_event_tickers(
    client,
    *,
    start_ts: int,
    end_ts: int,
    max_pages: int,
    page_size: int = SETTLED_FEED_PAGE_SIZE,
    rate_limit: Optional[RateLimitBudget] = None,
) -> SettledWindow:
    """Every event ticker with a market settled in ``[start_ts, end_ts]``.

    ``complete`` is true only when the cursor ran out inside ``max_pages``; a
    window that is not complete must not move a watermark.

    The filter is CHECKED, not trusted. A market whose ``settlement_ts`` is
    missing or outside the window means the venue did not apply the bounds we
    sent, and a feed that silently stopped filtering would read as an empty
    window walked correctly. That is a ``refusal``, and the run fails loud.

    A 429 re-asks the same page after a wait spent from ``rate_limit``
    (:class:`RateLimitBudget`); a re-ask is not a page. Without a budget, or
    once it is spent, a 429 is an ``error`` like any other failure, and the
    window is re-read next run.
    """
    out = SettledWindow(event_tickers=set())
    cursor: Optional[str] = None
    attempt = 0
    while out.pages < max_pages:
        try:
            markets, cursor = await client.get_markets(
                status="settled",
                limit=page_size,
                cursor=cursor,
                min_settled_ts=start_ts,
                max_settled_ts=end_ts,
                mve_filter="exclude",
            )
        except Exception as exc:  # noqa: BLE001 — reported; the window is re-read
            limited = _is_rate_limited(exc)
            wait = rate_limit.take(exc, attempt) if (limited and rate_limit) else None
            if wait is None:
                out.error = f"{type(exc).__name__}: {str(exc)[:160]}"
                if limited and rate_limit is not None and rate_limit.refused:
                    out.error += f" [not retried: {rate_limit.refused}]"
                return out
            await _settled_feed_sleep(wait)
            attempt += 1
            continue
        attempt = 0
        out.pages += 1
        for market in markets or []:
            settled_at = _parse(market.get("settlement_ts"))
            # One second of slack each side: the bounds are whole seconds and
            # the stamp carries microseconds.
            if settled_at is None or not (
                start_ts - 1 <= settled_at.timestamp() <= end_ts + 1
            ):
                out.refusal = (
                    f"venue returned {market.get('ticker')!r} settled at "
                    f"{market.get('settlement_ts')!r}, outside the requested window "
                    f"[{start_ts}, {end_ts}] — the settled-time filter was not applied"
                )
                return out
            out.markets += 1
            event_ticker = market.get("event_ticker")
            if event_ticker:
                out.event_tickers.add(event_ticker)
                if market.get("ticker"):
                    out.settled_legs.setdefault(event_ticker, set()).add(market["ticker"])
        if not cursor or not markets:
            out.complete = True
            return out
    return out


def fresh_feed_state(now: datetime) -> dict:
    """Head one step behind the present; backlog from the retention floor up to it.

    The trail starts where the head starts: everything older is the backlog's,
    read long after any listing delay, so the trail only revisits what the head
    reads, and waits :data:`SETTLED_FEED_TRAIL_LAG_S` before its first window.
    """
    head = int(now.timestamp()) - SETTLED_FEED_STEP_S
    return {
        "head": head,
        "head_step": SETTLED_FEED_STEP_S,
        # Nothing below the head has been listed to us yet, so nothing below it
        # is owed a re-read: everything older is the backlog's.
        "relist": head,
        "relist_step": SETTLED_FEED_STEP_S,
        "trail": head,
        "trail_step": SETTLED_FEED_STEP_S,
        "back": int((now - timedelta(days=SETTLED_FEED_BACKLOG_DAYS)).timestamp()),
        "back_end": head,
        "back_step": SETTLED_FEED_STEP_S,
        "owed": [],
        "owed_meta": {},
    }


async def _read_feed_state() -> Optional[dict]:
    """The stored state, or None when there is none or it does not parse."""
    try:
        import json

        from app.tasks.redis_state import get_async_redis_client

        raw = await get_async_redis_client().get(SETTLED_FEED_STATE_KEY)
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode()
        data = json.loads(raw)
        head = int(data["head"])
        state = {
            "head": head,
            "head_step": max(1, int(data.get("head_step") or SETTLED_FEED_STEP_S)),
            # A state written before the relist walk: its head was the last
            # run's present, read then, so nothing newer than ``head - R`` has
            # been read late enough to be certified.
            "relist": (
                int(data["relist"])
                if data.get("relist") is not None
                else head - SETTLED_FEED_OVERLAP_S
            ),
            "relist_step": max(1, int(data.get("relist_step") or SETTLED_FEED_STEP_S)),
            # A state written before the trail existed trails from the head on:
            # the re-read behind the head already covered what lies behind it.
            "trail": int(data["trail"]) if data.get("trail") is not None else head,
            "trail_step": max(1, int(data.get("trail_step") or SETTLED_FEED_STEP_S)),
            "back": int(data["back"]),
            "back_end": int(data["back_end"]),
            "back_step": max(1, int(data.get("back_step") or SETTLED_FEED_STEP_S)),
            "owed": [str(t) for t in (data.get("owed") or [])],
            "owed_meta": {
                str(t): {
                    "since": int(m["since"]),
                    "legs": [str(x) for x in (m.get("legs") or [])],
                }
                for t, m in (data.get("owed_meta") or {}).items()
            },
        }
        return state
    except Exception:  # noqa: BLE001 — an unreadable state is a fresh start
        return None


async def _write_feed_state(state: dict) -> bool:
    try:
        import json

        from app.tasks.redis_state import get_async_redis_client

        await get_async_redis_client().set(
            SETTLED_FEED_STATE_KEY,
            json.dumps(state, sort_keys=True),
            ex=SETTLED_FEED_STATE_TTL_S,
        )
        return True
    except Exception:  # noqa: BLE001
        return False


async def _open_rows_for_tickers(session_maker, tickers) -> list:
    """Our ``open`` Kalshi rows whose ``external_id`` is one of ``tickers``."""
    from sqlalchemy import bindparam

    if not tickers:
        return []
    stmt = text(SETTLED_FEED_SELECT_SQL).bindparams(bindparam("tickers", expanding=True))
    ordered = sorted(set(tickers))
    rows: list = []
    async with session_maker() as session:
        for i in range(0, len(ordered), SETTLED_FEED_LOOKUP_CHUNK):
            chunk = ordered[i : i + SETTLED_FEED_LOOKUP_CHUNK]
            rows.extend((await session.execute(stmt, {"tickers": chunk})).all())
    return rows


_FEED_COUNTERS = (
    "candidates",
    "venue_settled",
    "venue_partially_settled",
    "settled_without_date",
    "venue_voided",
    "unresolvable_at_venue",
    "venue_read_unconfirmed",
    "writes_applied",
    "errors",
)


async def run_settled_feed(
    *,
    concurrency: int = SWEEP_CONCURRENCY,
    apply: bool = True,
    max_pages: int = SETTLED_FEED_MAX_PAGES,
    max_rows: int = SETTLED_FEED_MAX_ROWS,
    session_maker: Optional[Callable] = None,
    client_factory: Optional[Callable[[], object]] = None,
    now: Optional[datetime] = None,
) -> dict:
    """Close what the venue settled: owed retries, head, relist, trail, backlog.

    One beat run, in five phases that share the run's page and row budgets:

    1. OWED. Re-ask the venue about tickers a previous window matched and could
       not read or could not confirm. A ticker leaves the list when a read
       confirms the listing, when its row is no longer ``open``, or — retired by
       name — when its listing window passes the venue's retention floor.
    2. HEAD. Walk ``[head, present]`` in windows: read every settled market
       in the window, look up our ``open`` rows by event ticker, send them
       through :func:`run_backfill` (the all-legs read and :data:`UPDATE_SQL`),
       record any errored or unconfirmed ticker as owed, then persist ``head``
       at the window's end.
    3. RELIST. The same, over ``[relist, head0]``: from the certified mark
       (:data:`SETTLED_FEED_OVERLAP_S`) to where the head stood when the run
       began. Its own step, so a narrowed head step cannot shorten it; a spent
       budget leaves the mark where the walk stopped, so the next run resumes.
    4. TRAIL. The same, over ``[trail, present - SETTLED_FEED_TRAIL_LAG_S]``,
       no re-read: every window read once more in full, a day later, for a
       listing later than the relist's allowance.
    5. BACKLOG. The same, over ``[back, back_end]``, with whatever budget the
       head, the relist and the trail left.

    A window that is not finished — budget spent mid-window, a venue page error,
    a refused filter, a full owed list — leaves its watermark where it was, so
    the next run re-reads that window. Re-reading is safe: a row closed the
    first time is no longer ``open``.

    A 429 is not yet an error for the head and the relist: they re-ask the page
    from one run-wide :class:`RateLimitBudget` (honouring ``Retry-After``). The
    trail and the backlog get no retries and stop at their first 429, so they
    never spend a retry or a request the head needs. A 429 the budget cannot
    cover is the page error above.

    ``apply=False`` reads and derives one head window but writes nothing and
    persists nothing, so a dry run cannot move a watermark or clear a debt.

    The sweep's rotating cursor is never read here. That is the repair
    CERT-4117 named: whether the next cadence asks about an early final does not
    depend on where the population sweep stands in its cycle.
    """
    now = now or datetime.now(timezone.utc)
    maker = session_maker or default_session_maker()
    factory = client_factory or KalshiAPIService
    # The present. Late listings are covered by the relist
    # (:data:`SETTLED_FEED_OVERLAP_S`), not by leaving the newest minutes unread.
    ceiling = int(now.timestamp())
    # The trail reads nothing newer than a day ago (:data:`SETTLED_FEED_TRAIL_LAG_S`).
    trail_end = ceiling - SETTLED_FEED_TRAIL_LAG_S

    stored = await _read_feed_state()
    bootstrapped = stored is None
    state = stored if stored is not None else fresh_feed_state(now)
    meta = state.setdefault("owed_meta", {})
    for ticker in state["owed"]:
        # An entry with no record of its window cannot be dated, so it is dated
        # now: it is retried for the full retention span rather than retired.
        meta.setdefault(ticker, {"since": int(now.timestamp()), "legs": []})
    # The relist re-reads from its certified mark to where the head stands NOW,
    # before the head moves. What a read this run can certify: stamps at least
    # the allowance older than the present (:data:`SETTLED_FEED_OVERLAP_S`).
    head0 = state["head"]
    certify_to = ceiling - SETTLED_FEED_OVERLAP_S
    state["relist"] = min(state["relist"], head0)
    before = dict(state, owed=list(state["owed"]))
    purge_floor_ts = int((now - timedelta(days=PROVABLY_PURGED_AGE_DAYS)).timestamp())
    retired: list[str] = []

    totals = {k: 0 for k in _FEED_COUNTERS}
    totals.update(pages=0, venue_markets_seen=0, event_tickers_seen=0, rows_matched=0)
    progress = {"owed": 0, "head": 0, "relist": 0, "trail": 0, "back": 0}
    owed_asked = owed_errored = 0
    stop: dict = {"owed": None, "head": None, "relist": None, "trail": None, "back": None}
    refusal: Optional[str] = None
    persisted = True
    samples: list[dict] = []
    # One allowance for the whole run, spent only by the walks named in
    # :data:`SETTLED_FEED_RETRYING_WALKS`.
    rate_limit = RateLimitBudget()

    async def _ask(rows, legs: dict) -> list[str]:
        """The all-legs read and write for ``rows``; returns the tickers still owed.

        Owed = the read errored, or it answered without confirming the listing
        (no event, no legs, or a listed leg not yet terminal).
        """
        report = await run_backfill(
            session_maker=maker,
            client_factory=factory,
            limit=len(rows),
            apply=apply,
            concurrency=concurrency,
            now=now,
            rows=rows,
            venue_settled_legs=legs,
        )
        stats = report.get("stats") or {}
        for key in _FEED_COUNTERS:
            totals[key] += max(0, int(stats.get(key) or 0))
        if len(samples) < 10:
            samples.extend(
                {"id": r[0], "external_id": r[1]} for r in rows[: 10 - len(samples)]
            )
        return list(report.get("errored_tickers") or []) + list(
            report.get("unconfirmed_tickers") or []
        )

    def _owe(tickers, since: int, legs: dict) -> None:
        for ticker in tickers:
            if ticker not in state["owed"]:
                state["owed"].append(ticker)
            held = meta.get(ticker) or {"since": since, "legs": []}
            merged = sorted(set(held["legs"]) | set(legs.get(ticker) or ()))
            meta[ticker] = {
                "since": max(held["since"], since),
                "legs": merged[:SETTLED_FEED_OWED_LEGS_MAX],
            }

    def _durable() -> dict:
        # In-run, ``relist`` is the walk's position; stored, it is the certified
        # mark. A stamp read this run but younger than ``certify_to`` is not yet
        # certified, so a run that dies after reading it re-reads it next run.
        return dict(state, relist=min(state["relist"], max(before["relist"], certify_to)))

    async def _persist() -> bool:
        nonlocal persisted
        if not apply:
            return True
        ok = await _write_feed_state(_durable())
        persisted = persisted and ok
        return ok

    # --- 1. Owed retries -------------------------------------------------
    if state["owed"] and apply:
        # Past the venue's retention floor no read can confirm the listing, so
        # asking can only spend budget. Retired by name, never silently.
        retired = [t for t in state["owed"] if meta[t]["since"] < purge_floor_ts]
        if retired:
            gone = set(retired)
            state["owed"] = [t for t in state["owed"] if t not in gone]
    if state["owed"]:
        batch = state["owed"][:SETTLED_FEED_OWED_RETRY_PER_RUN]
        rows = await _open_rows_for_tickers(maker, batch)
        still_open = {r[1] for r in rows}
        legs = {t: set(meta[t]["legs"]) for t in batch}
        errors_before = totals["errors"]
        unpaid = set(await _ask(rows, legs)) if rows else set()
        owed_asked, owed_errored = len(rows), totals["errors"] - errors_before
        if apply:
            # Confirmed, or no longer open here: the debt is paid. Still erroring
            # or still unconfirmed: it goes to the back of the list so the next
            # run tries the others.
            kept = [t for t in batch if t in still_open and t in unpaid]
            state["owed"] = state["owed"][len(batch) :] + kept
            progress["owed"] = len(batch) - len(kept)
    if apply:
        for ticker in [t for t in meta if t not in state["owed"]]:
            del meta[ticker]
        if before["owed"]:
            await _persist()

    client = factory()
    try:

        async def _walk(name: str, end_bound: Optional[int]) -> None:
            nonlocal refusal
            wm_key, step_key = name, f"{name}_step"
            while True:
                limit_ts = ceiling if end_bound is None else min(end_bound, ceiling)
                if state[wm_key] >= limit_ts:
                    return
                pages_left = max_pages - totals["pages"]
                if pages_left <= 0:
                    stop[name] = "page budget spent"
                    return
                if totals["candidates"] >= max_rows:
                    stop[name] = "row budget spent"
                    return
                mark = state[wm_key]
                end = min(mark + state[step_key], limit_ts)
                window = await fetch_settled_event_tickers(
                    client,
                    start_ts=mark,
                    end_ts=end,
                    max_pages=pages_left,
                    rate_limit=rate_limit if name in SETTLED_FEED_RETRYING_WALKS else None,
                )
                totals["pages"] += window.pages
                if window.refusal:
                    refusal = window.refusal
                    stop[name] = "venue filter refused"
                    return
                if window.error:
                    stop[name] = f"venue page error: {window.error}"
                    return
                if not window.complete:
                    if state[step_key] > 1:
                        # This window does not fit in the pages left. Halve it
                        # so a later run can finish a step. Not only when the
                        # walk had the whole run: a walk that runs after the
                        # head never does, and would otherwise retry the same
                        # too-wide window forever. A finished window grows the
                        # step back.
                        state[step_key] = max(1, (end - mark) // 2)
                        await _persist()
                    stop[name] = "page budget spent mid-window"
                    return

                rows = await _open_rows_for_tickers(maker, window.event_tickers)
                remaining = max_rows - totals["candidates"]
                deferred: list = []
                if len(rows) > remaining:
                    # Judged on the WALKS' rows, not the owed retries: those run
                    # first every run while the list is non-empty, so a test on
                    # all candidates would hold this window forever.
                    if totals["candidates"] > owed_asked:
                        stop[name] = "row budget spent"
                        return
                    if state[step_key] > 1:
                        # More rows than a whole run may ask about: narrow the
                        # window and read it again inside this run.
                        state[step_key] = max(1, (end - mark) // 2)
                        continue
                    # One-second step and still too many (2722-ONE-SECOND-ROW-
                    # CAP): the cap is literal. Ask what fits and owe the rest,
                    # so the watermark still moves and no row is dropped.
                    rows, deferred = rows[:remaining], rows[remaining:]

                totals["venue_markets_seen"] += window.markets
                totals["event_tickers_seen"] += len(window.event_tickers)
                totals["rows_matched"] += len(rows)
                errored = await _ask(rows, window.settled_legs) if rows else []
                errored += [r[1] for r in deferred]

                if not apply:
                    progress[name] += 1
                    stop[name] = "dry run"
                    return

                new_owed = [t for t in dict.fromkeys(errored) if t not in state["owed"]]
                if len(state["owed"]) + len(new_owed) > SETTLED_FEED_OWED_MAX:
                    stop[name] = (
                        f"owed list full ({len(state['owed'])}/{SETTLED_FEED_OWED_MAX}); "
                        "the window is re-read once retries drain it"
                    )
                    return
                # Every unpaid ticker, not only the new ones: one already owed
                # gains this window's legs and date.
                _owe(list(dict.fromkeys(errored)), end, window.settled_legs)
                state[wm_key] = end
                state[step_key] = min(SETTLED_FEED_STEP_S, state[step_key] * 2)
                progress[name] += 1
                if not await _persist():
                    stop[name] = "state not persisted"
                    return

        await _walk("head", None)
        if refusal is None and persisted and apply:
            await _walk("relist", head0)
            if state["relist"] >= head0:
                # Re-read through head0, and the head read on from there this
                # run, so everything up to the head was read now.
                state["relist"] = max(state["relist"], state["head"])
                if not await _persist():
                    stop["relist"] = "state not persisted"
        if refusal is None and persisted and apply:
            await _walk("trail", trail_end)
        if refusal is None and persisted and apply:
            await _walk("back", state["back_end"])
    finally:
        close = getattr(client, "close", None)
        if close is not None:
            maybe = close()
            if asyncio.iscoroutine(maybe):
                await maybe

    def _iso_ts(ts: int) -> str:
        return datetime.fromtimestamp(ts, timezone.utc).isoformat()

    head_behind = max(0, ceiling - state["head"])
    relist_behind = max(0, head0 - state["relist"])
    state = _durable()
    trail_behind = max(0, trail_end - state["trail"])
    walked_rows = totals["candidates"] - owed_asked
    walked_errors = totals["errors"] - owed_errored
    back_behind = max(0, min(state["back_end"], ceiling) - state["back"])
    report = {
        "mode": "APPLY" if apply else "DRY_RUN",
        "selection": "settled_feed",
        "measured_at": now.isoformat(),
        "bootstrapped": bootstrapped,
        "ceiling": _iso_ts(ceiling),
        "head_before": _iso_ts(before["head"]),
        "head_after": _iso_ts(state["head"]),
        "head_behind_seconds": head_behind,
        "head_caught_up": head_behind == 0,
        "head_windows": progress["head"],
        "head_stop": stop["head"],
        "relist_before": _iso_ts(before["relist"]),
        "relist_after": _iso_ts(state["relist"]),
        "relist_end": _iso_ts(head0),
        "relist_behind_seconds": relist_behind,
        "relist_windows": progress["relist"],
        "relist_stop": stop["relist"],
        "trail_before": _iso_ts(before["trail"]),
        "trail_after": _iso_ts(state["trail"]),
        "trail_end": _iso_ts(trail_end),
        "trail_behind_seconds": trail_behind,
        "trail_windows": progress["trail"],
        "trail_stop": stop["trail"],
        "backlog_before": _iso_ts(before["back"]),
        "backlog_after": _iso_ts(state["back"]),
        "backlog_end": _iso_ts(state["back_end"]),
        "backlog_behind_seconds": back_behind,
        "backlog_windows": progress["back"],
        "backlog_stop": stop["back"],
        "owed_before": len(before["owed"]),
        "owed_paid": progress["owed"],
        "owed_after": len(state["owed"]),
        "owed_tickers": list(state["owed"][:50]),
        "owed_retired_purged": len(retired),
        "owed_retired_tickers": retired[:50],
        "refusal": refusal,
        "venue_429_retries": rate_limit.retried,
        "venue_429_waited_seconds": round(rate_limit.waited_s, 3),
        "venue_429_not_retried": rate_limit.refused,
        "state_persisted": persisted,
        "matched_samples": samples,
        "stats": totals,
    }

    if refusal:
        report["terminal"] = "failed"
        report["terminal_reason"] = refusal
    elif not persisted:
        report["terminal"] = "failed"
        report["terminal_reason"] = (
            "feed state not persisted — the next run re-reads from "
            f"{report['head_before']} (head), {report['relist_before']} (relist), "
            f"{report['trail_before']} (trail) and "
            f"{report['backlog_before']} (backlog)"
        )
    elif walked_rows and walked_errors >= walked_rows:
        # Judged on the walks' rows only. An owed ticker that keeps erroring is
        # the debt below, not an outage; every fresh row erroring is.
        report["terminal"] = "failed"
        report["terminal_reason"] = (
            f"all {walked_rows} rows matched this run errored at the venue"
        )
    elif state["owed"]:
        report["terminal"] = "partial"
        report["terminal_reason"] = (
            f"{len(state['owed'])} venue-settled tickers are owed a re-read "
            "(their event read errored or did not confirm the listing); "
            "retried first every run"
        )
    elif retired:
        report["terminal"] = "partial"
        report["terminal_reason"] = (
            f"{len(retired)} owed tickers retired unconfirmed: their listing is "
            f"older than the venue's {PROVABLY_PURGED_AGE_DAYS}-day retention, "
            "so no read can confirm it"
        )
    elif head_behind and progress["head"] == 0:
        report["terminal"] = "partial"
        report["terminal_reason"] = (
            f"no head window finished ({stop['head']}); {head_behind}s of "
            "settlements behind the venue, re-read next run"
        )
    elif relist_behind and progress["relist"] == 0 and apply:
        report["terminal"] = "partial"
        report["terminal_reason"] = (
            f"head current, relist made no progress ({stop['relist']}); "
            f"{relist_behind}s behind where the head began not yet re-read for "
            "late listings"
        )
    elif trail_behind and progress["trail"] == 0 and apply:
        report["terminal"] = "partial"
        report["terminal_reason"] = (
            f"head current, trail made no progress ({stop['trail']}); "
            f"{trail_behind}s of settlements not yet read a second time"
        )
    elif back_behind and progress["back"] == 0 and apply:
        report["terminal"] = "partial"
        report["terminal_reason"] = (
            f"head current, backlog made no progress ({stop['back']}); "
            f"{back_behind}s of history still to walk"
        )
    else:
        report["terminal"] = "complete"
    return report

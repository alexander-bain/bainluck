"""When did a game actually END, and is it safe to call it over?

Two staleness nets close events on elapsed wall-clock when no data source caught
the finish: ``espn_sync._transition_event_statuses_impl`` and
``odds_polling.detect_and_close_stale_events``. Both used ``now()`` as the
completion time and neither checked whether the game was still being played.
That combination is the PRODUCER of the CAL-P002 defect class:

  * A game that runs long (extra innings, overtime, a rain delay) exceeds its
    sport's max duration while still in progress. The net closes it, keeps
    whatever score the last poll happened to have written, and grades the blend
    to 1.0/0.0 off that mid-game number. An NBA row was found holding a literal
    halftime score, 45-56, for a game that finished 87-109 — with the derived
    "winner" inverted, which is what calibration then grades against.
  * ``completed_at = now()`` is a backend processing timestamp, not a game-end
    time (gotcha #22). It is wrong by however long the net took to notice, and
    it is what chart domains and "settled" language stand on.

``espn_sync``'s docstring has always PROMISED the missing guard — "live → closed:
commence_time + max_duration has passed AND no score updates in the last 30 min"
— but no such check was ever written. This module implements it, and derives the
completion time from the same evidence, so one query answers both questions.

The evidence is the last real post-commence snapshot from any source. If a source
captured something in the last ``STILL_ACTIVE_MINUTES``, the game is very likely
still being played and closing it would freeze a mid-game score. If nothing has
been captured for longer than that, the last capture is the best available
estimate of when the game ended.

Shared by both nets and by ``scripts/repair_event_final_scores.py`` so the
producer and the repair can never drift on what "when did this end" means.

It also answers the question one step earlier in the same chain — *did it
START?* — because both nets measure elapsed time from ``commence_time`` and
neither ever asked whether that field held a start anybody reported. See
``commence_time_is_a_reported_start``.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.utils.sport_keys import statpal_anchor_is_shadow

# ── Is this commence_time a START, or a stand-in for one? (q076) ─────────────
#
#: The one ``events.commence_time_source`` value that says, in the writer's own
#: words, that no schedule published a time for this fixture.
#:
#: ``prediction_market_matching.auto_create_commence_time`` stamps it when it
#: falls back to the DATE parsed out of a Kalshi ticker, because Kalshi's own
#: ``commence_time`` is a close/resolution time (gotcha #14) and disagreed with
#: it. A ticker date has no time-of-day, so the value it resolves to is
#: **midnight UTC** — a day, rendered as an instant.
#:
#: This is provenance, not a heuristic. q066b established that CLUSTERING is not
#: a placeholder signature (a Saturday 3pm card genuinely is ten simultaneous
#: kickoffs, and ESPN's real order of play gives 15:05Z to three US Open matches
#: at once), so nothing here looks at the hour, the date, or how many rows share
#: a stamp. It reads the field where the writer already recorded what it did.
TICKER_DERIVED_COMMENCE_SOURCE = "kalshi_ticker"

#: Every provenance that means "derived because nothing published one". A set of
#: one today; named so a future derived source joins the rule instead of
#: inheriting the clock by omission.
DERIVED_COMMENCE_SOURCES = frozenset({TICKER_DERIVED_COMMENCE_SOURCE})

#: #3488/#3544. What Kalshi's `/markets` calls ``occurrence_datetime``: a
#: published hour from the venue, as opposed to ``close_time``, which is a
#: multi-day settlement backstop (gotcha #14). Deliberately NOT in
#: ``DERIVED_COMMENCE_SOURCES`` — that set means "nothing published one", and
#: here something did. The contrast with ``kalshi_ticker`` is the whole point of
#: naming it separately: same provider, same row, but a published hour instead
#: of a day parsed out of a ticker.
#:
#: 🔴 **IT IS NOT THE HOUR THE THING STARTS, AND THIS ENTRY SAID SO UNTIL #5905.**
#: Read at the venue 2026-09-13 (notice 26), ``occurrence_datetime`` is
#: byte-identical to ``expected_expiration_time`` on every market returned — when
#: the contract is expected to RESOLVE, which is after the thing has finished.
#: Measured against rows a schedule provider anchored, it sits exactly 180
#: minutes after a soccer kick-off, 11 of 11, and the same 3h pad shows on NFL.
#: ``app/utils/kalshi_occurrence_start.py`` carries the venue reads, the census,
#: and the recovery — and the reason the pad may not be inherited by MMA (255 to
#: 345 minutes, a spread) or boxing (~14 days).
#:
#: What this entry does NOT change is :func:`commence_time_is_a_reported_start`,
#: which still answers True here. That is deliberate and it is a KNOWN
#: OUTSTANDING DEFECT, not an endorsement: a row promoted on this instant goes
#: ``live`` about when the match ends. It is left alone because #5905 ships a
#: serve-time recovery that writes nothing, and flipping a clock rule is a
#: separate change with its own population to measure (2 rows carried this
#: provenance on 2026-09-13). Tracked on #5905.
KALSHI_OCCURRENCE_COMMENCE_SOURCE = "kalshi_occurrence"

#: #6073. What Gamma calls ``startTime`` on the event and ``gameStartTime`` on
#: each nested market: the instant the fixture is played, stamped at ingest into
#: ``market_metadata['venue_game_start']`` by ``tasks.polymarket`` (#4965).
#:
#: Named for the same reason ``kalshi_ticker`` is: to record WHICH of a
#: provider's two time fields answered. A Polymarket market's own
#: ``commence_time`` column carries Gamma's ``startDate`` — the LISTING stamp,
#: the moment the market was published — and ``_create_event_from_prediction_market``
#: dated every row it minted from it. Measured on production 2026-09-14: four
#: ITF tennis fixtures minted 11.0h, 12.8h, 12.8h and 17.8h BEFORE the venue's
#: own start, so each sailed past its stand-in kickoff and rendered ``LIVE`` on
#: a match nobody had played (event 15312412, hero badged LIVE at 04:55Z for a
#: 13:00Z start). The offsets all differ, which is what rules out a timezone
#: constant and names the field.
#:
#: Deliberately NOT in ``DERIVED_COMMENCE_SOURCES`` — that set means "nothing
#: published one", and here the venue published exactly this. It is a real
#: time-of-day instant, not a date resolved to midnight, so a row promoted off
#: it is promoted off a start the venue reported. ``kalshi_occurrence``'s
#: 3h-after-the-whistle defect (above) is not shared: that field is a settlement
#: backstop wearing a start's name, this one is the start.
POLYMARKET_VENUE_COMMENCE_SOURCE = "polymarket_venue"

#: #9827. The instant a Kalshi esports ticker names in its HHMM — the one field
#: Kalshi publishes that IS a start. `KXCS2GAME-26OCT010630PSNAREV` reads 06:30
#: US Eastern, 10:30Z, and Polymarket's `gameStartTime` for the same match says
#: 10:30Z too.
#:
#: Named apart from BOTH of its neighbours, because each would be a lie here:
#: ``kalshi_ticker`` is a DATE resolved to midnight (a stand-in, and in
#: ``DERIVED_COMMENCE_SOURCES``), and ``kalshi`` is ``occurrence_datetime``, the
#: expected expiration that every reader in ``KALSHI_OCCURRENCE_TIMED_SOURCES``
#: treats as the far end of the contest. Measured on production 2026-09-30: of
#: the Kalshi esports rows minted in 10 days, 404 sat exactly +4.00h after their
#: ticker's instant and none at 0 — the rows went LIVE as the match ended.
#:
#: A published time of day, so a clock may run from it (not derived), and a
#: market's word, so it is market-born and ranks with ``kalshi``.
KALSHI_TICKER_TIME_COMMENCE_SOURCE = "kalshi_ticker_time"


def commence_time_is_a_reported_start(commence_time_source) -> bool:
    """May a clock be run from this event's ``commence_time``?

    False ⇒ the field holds a stand-in, and every rule that reads it as an
    instant is reading something nobody reported. ``scheduled → live`` on
    ``commence_time <= now`` is such a rule, and it is the first domino: a row
    promoted off a stand-in then has ``hours_since_start`` measured from it, and
    the staleness nets settle it at the sport's maximum duration with whatever
    score it never had.

    MEASURED, production 2026-09-01. Of every event ever stamped
    ``kalshi_ticker``, **705 are ``closed`` and all 705 carry no score** — 468 of
    them in the preceding seven days. Not "mostly"; the whole population. This
    provenance has never once produced a settled row with a result, so declining
    to start its clock cannot cost a single real one. The 181 still ``scheduled``
    include 40 US Open matches — Alcaraz, Sabalenka, Swiatek, Osaka, Medvedev,
    Pegula — stamped ``2026-09-02T00:00:00Z``, i.e. midnight UTC of a ticker
    date, for matches played in the AFTERNOON of September 2. Each one holds live
    Kalshi markets and would have gone LIVE at 5:00 pm PT on the 1st and FINAL,
    unscored, before midnight.

    ── WHY REFUSING IS THE WHOLE FIX, AND NOT HALF OF ONE ──

    The obvious alternative is to promote such a row when some source has
    captured a post-commence snapshot, mirroring
    :func:`game_may_still_be_running`. It does not work HERE, and the asymmetry
    is worth stating because it looks like it should. That guard asks "is a game
    we know started still going?", where a snapshot after a REAL start is
    evidence of play. This one would ask "did a game start?", where a snapshot
    after a MIDNIGHT STAND-IN is evidence of nothing — Kalshi prices tomorrow's
    match all night, so every row would qualify and the guard would be a no-op
    that reads as a safeguard.

    So the honest answer is the plain one, and it is ``derive_completed_at``'s
    own principle one field over: **we do not have a start, so we do not act as
    if we do.** ``commence_time`` is ``NOT NULL`` and load-bearing for ordering
    and windowing, so the row keeps its stand-in and simply stops driving state
    off it. It is not stranded: ``_SOURCE_PRIORITY`` ranks this provenance 0 and
    "an unknown current source confers no immunity", so the moment odds_api,
    ESPN or StatPal publishes a real time onto the row, the source changes with
    it and the clock starts normally.

    A ``None`` source is deliberately NOT derived. Most of the table predates the
    column, and treating unknown provenance as un-startable would freeze the
    ordinary promotion path for nearly every event on the site — the opposite
    error, and a far larger one.
    """
    return commence_time_source not in DERIVED_COMMENCE_SOURCES


#: How long the Odds API must have been listing the row's sport, pre-game,
#: WITHOUT this row in the feed before the row's start stops counting (#8755).
#:
#: One ``/odds`` call returns every listed event of a sport, so a sport that
#: was polled pre-game while this row's own sightings stopped is a sport whose
#: feed no longer contains it. The margin is the polling cadence, not a guess
#: at the answer: the slowest tier's ``later`` interval is 4h
#: (``SPORT_TIER_MULTIPLIERS[3]`` × 1h) before adaptive slowdown, so 12h is
#: three missed polls of the slowest sport. The specimen's gap was 46h.
WITHDRAWN_LISTING_GAP = timedelta(hours=12)

#: One row per candidate: when the Odds API last listed THIS row, and when it
#: last listed any OTHER row of the same sport while that row was still a
#: future game. ``GREATEST(captured_at, valid_until)`` because an unchanged
#: line is written once and re-sighted into ``valid_until`` (#7617). The sport
#: read is inside a ``CASE`` so it only runs for a row whose own sightings are
#: already older than the gap — a listed row costs one index lookup.
#:
#: The sibling sighting is PRE-GAME only (clamped to the sibling's kickoff).
#: Under the quota guard's LIVE_ONLY mode the sport's live games keep being
#: seen while every pre-game row goes quiet, and a live-only sighting would
#: then read every real fixture as withdrawn.
ODDS_API_LISTING_SIGHTINGS_SQL = """
    SELECT c.id AS listing_event_id,
           own.last_seen AS listing_last_seen,
           CASE WHEN own.last_seen < :stale_before THEN (
               SELECT max(LEAST(GREATEST(o.captured_at, o.valid_until),
                                s.commence_time))
               FROM events s
               JOIN odds_snapshots o ON o.event_id = s.id
               WHERE s.sport_id = c.sport_id
                 AND s.commence_time >= :siblings_from
                 AND s.commence_time <= :siblings_to
                 AND o.captured_at < s.commence_time
           ) END AS sport_last_seen
    FROM events c
    CROSS JOIN LATERAL (
        SELECT max(GREATEST(o.captured_at, o.valid_until)) AS last_seen
        FROM odds_snapshots o
        WHERE o.event_id = c.id
    ) own
    WHERE c.id = ANY(:event_ids)
"""


def odds_api_listing_withdrawn(
    commence_time_source,
    espn_id,
    statpal_fixture_id,
    has_play_evidence,
    listing_last_seen,
    sport_last_seen,
) -> bool:
    """Has the only source that ever listed this row stopped listing it? (#8755)

    True ⇒ ``scheduled → live`` must not promote it on the clock. The row's
    start was reported by the Odds API, the Odds API has since dropped the
    event from a feed it is still publishing, and nothing else — no authority,
    no play — has spoken about the row. Its start is a withdrawn report.

    MEASURED, production 2026-09-26. ``/events/15318133`` Liberty @ Lynx went
    LIVE at 00:30Z 9/26 and read LIVE with no score for 2.5h over a FanDuel
    line from Wednesday. The Odds API last listed it at 02:36Z 9/24 and was
    still listing other WNBA games minutes before the promotion; ESPN has the
    game on Sunday. Over the three days before, four unanchored odds_api rows
    had their last sighting 2h+ before their own start, and none of the four
    ever received a score. A held row that the Odds API lists again is promoted
    on the next pass — the hold ends on evidence, not a timer.

    Every clause is a way the row could still be real, so every clause fails
    OPEN:

    * any other provenance — only the Odds API's feed is being read here;
    * an ``espn_id`` or ``statpal_fixture_id`` — an authority knows the row and
      its own passes decide the state (``authority_not_started_holds``);
    * play evidence — a score, period or clock beats a missing listing;
    * no sighting of the row at all — nothing to compare; rows born from the
      scores path carry no odds and do get results (Allsvenskan, 9/25);
    * no pre-game sighting of the sport — the feed may simply not be polled
      (quota FULL_STOP), which says nothing about this row.
    """
    if commence_time_source != ODDS_API_COMMENCE_SOURCE:
        return False
    if row_carries_an_authority_id(espn_id, statpal_fixture_id):
        return False
    if has_play_evidence:
        return False
    if listing_last_seen is None or sport_last_seen is None:
        return False
    return sport_last_seen - listing_last_seen >= WITHDRAWN_LISTING_GAP


# ── A VENUE STAMP DOES NOT START A MATCH OUR SCHEDULE PUTS LATER (#9588) ──────
#
#: The market stamps that name no start. ``kalshi`` is a Kalshi market's own
#: ``commence_time`` (gotcha #14: a close/expiry time), ``kalshi_occurrence`` is
#: the settlement backstop #5905 measured, and ``polymarket`` is Gamma's
#: ``startDate`` listing stamp (``tasks.polymarket.LISTING_COMMENCE_SOURCE``).
#: ``polymarket_venue`` is deliberately absent: Gamma's ``startTime`` is the
#: fixture instant (#6073), and on 2026-09-29 it put Chengdu doubles 15320657 on
#: court while StatPal still said three hours later. ``kalshi_ticker`` is absent
#: because ``commence_time_is_a_reported_start`` already holds it.
VENUE_STAMP_COMMENCE_SOURCES = frozenset({
    "kalshi",
    KALSHI_OCCURRENCE_COMMENCE_SOURCE,
    "polymarket",
})

#: How far StatPal's start must sit after the row's own before the two count as
#: a disagreement. A lesser gap is two readings of one session and is left to
#: the clock. It is also the band the census below was taken on.
STATPAL_LATER_SESSION_MARGIN = timedelta(hours=1)

#: StatPal's start as ``link_tennis_statpal_fixtures`` recorded it on the anchor
#: (``claim_context.statpal_start_time``). Keyed by event, and filtered to the
#: row's CURRENT fixture in Python (:func:`statpal_start_from_anchors`), so an
#: anchor for a fixture the row no longer carries says nothing.
STATPAL_SCHEDULED_START_SQL = """
    SELECT a.event_id,
           a.source_id,
           a.first_seen_at,
           a.claim_context->>'statpal_start_time' AS statpal_start_time
    FROM event_provider_anchors a
    WHERE a.event_id = ANY(:event_ids)
      AND a.source = 'statpal'
"""


def statpal_schedule_candidate(
    commence_time_source, statpal_fixture_id, has_play_evidence
) -> bool:
    """May StatPal's schedule speak for this row's state? (#9588)

    The cheap, in-memory half of :func:`statpal_names_a_later_session`, so the
    anchor read runs only for rows that could be held.
    """
    if commence_time_source not in VENUE_STAMP_COMMENCE_SOURCES:
        return False
    if not row_carries_an_authority_id(None, statpal_fixture_id):
        return False
    return not has_play_evidence


def statpal_start_from_anchors(rows, statpal_fixture_id):
    """StatPal's recorded start for the row's current fixture, or None.

    ``rows`` carry ``source_id``, ``first_seen_at`` and ``statpal_start_time``
    (an ISO string, as the JSONB holds it). Only a ``tennis:<id>`` anchor naming
    the row's own ``statpal_fixture_id`` counts. That is the only writer of the
    key. If there are several, the newest wins. An unparseable value is no
    value.
    """
    fixture = str(statpal_fixture_id or "").strip()
    if not fixture:
        return None
    wanted = f"tennis:{fixture}"
    best = None
    for row in rows:
        if row.source_id != wanted or not row.statpal_start_time:
            continue
        try:
            start = datetime.fromisoformat(str(row.statpal_start_time))
        except ValueError:
            continue
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        key = row.first_seen_at or datetime.min.replace(tzinfo=timezone.utc)
        if best is None or key > best[0]:
            best = (key, start)
    return best[1] if best else None


def statpal_names_a_later_session(
    commence_time_source,
    statpal_fixture_id,
    has_play_evidence,
    commence_time,
    statpal_start,
    now,
) -> bool:
    """Does our own StatPal anchor put this match in a later session? (#9588)

    True ⇒ the row is not live on the clock. ``scheduled → live`` must not
    promote it, and a row the clock already promoted goes back to
    ``scheduled``. The row's start is a venue stamp that names no start, and
    StatPal, the schedule the row is anchored to, puts the match materially
    later and has not reached it yet.

    MEASURED, production 2026-09-29 09:22Z. ``/events/15320754`` Bublik / Shang
    v Cerundolo / Rinderknech read LIVE with no score from 05:00Z 9/29, Kalshi's
    ``expected_expiration_time``. StatPal (``tennis:2638141``) had it at 02:00Z
    9/30, the Beijing session start, and ESPN at 05:30Z 9/30. All seven Beijing
    doubles rows had the same shape. Over the 21 days before, 37 rows stamped
    ``kalshi``/``polymarket`` had a StatPal start more than
    :data:`STATPAL_LATER_SESSION_MARGIN` after their own: US Open, São Paulo,
    Guadalajara, Seoul, Singapore, Hangzhou and Beijing doubles and qualifying.
    None of the 37 ever got a score, and none ended before StatPal's start.
    The same test over ``odds_api`` rows found two Guadalajara singles played a
    day BEFORE StatPal's stamp. That is why only a venue stamp is read here: a
    reported start is not overruled by StatPal.

    The hold ends at StatPal's start, when the clock runs as before. It also
    ends on evidence: play on the row, or a better source rewriting
    ``commence_time_source``. Every clause fails OPEN.

    The band StatPal's start may sit in is
    :data:`STATPAL_LATER_SESSION_HORIZON`, the same constant every reader of
    the stamp honours (#9613), so a row this holds is never a row a reader
    calls "No result reported". Beyond it the hold fails OPEN.
    """
    start = statpal_later_session_clock(
        commence_time_source,
        statpal_fixture_id,
        has_play_evidence,
        commence_time,
        statpal_start,
    )
    return start is not None and now < start


def statpal_later_session_clock(
    commence_time_source,
    statpal_fixture_id,
    has_play_evidence,
    commence_time,
    statpal_start,
):
    """StatPal's start when it is this row's real start, else None. #9588, #9613.

    The clock-free half of :func:`statpal_names_a_later_session`. Before
    StatPal's start it is the hold. After it, it is where the row's clock
    starts: ``transition_event_statuses`` measures a promoted row's staleness
    from here, not from the venue stamp. Otherwise a match promoted at its
    Beijing session would be 21 hours "past its start" on the same pass and be
    suspended before a ball was hit.
    """
    if not statpal_schedule_candidate(
        commence_time_source, statpal_fixture_id, has_play_evidence
    ):
        return None
    if statpal_start is None or commence_time is None:
        return None
    gap = statpal_start - commence_time
    if gap <= STATPAL_LATER_SESSION_MARGIN or gap > STATPAL_LATER_SESSION_HORIZON:
        return None
    return statpal_start


# ── The #9588 hold, as the readers that cannot run it see it (#9613) ─────────
#
# The hold above is decided inside `transition_event_statuses`, which reads the
# StatPal anchor. The serve path and the rails do not, so a held row stayed
# `scheduled` (good) and still served `started_without_result: true` off its
# venue stamp: `/events/15320754` read "No result reported" on 2026-09-29 11:50Z
# for a match StatPal had at 02:00Z 9/30. The task records its answer on the
# row, in the `win_probability_sources` mirror that already carries
# `espn_not_started_at` for #9195's reason, and every reader reads that.
#
# The value is StatPal's start, so the stamp runs out on its own at the instant
# the hold would have. It is honoured only while the row's own start is inside
# STATPAL_LATER_SESSION_HORIZON. The task revisits a stamped row every pass for
# that long and rewrites or clears the stamp, so a reader never trusts a stamp
# the task has stopped maintaining. The upper bound gives the SQL half a text
# range that a malformed value cannot satisfy.
STATPAL_LATER_SESSION_KEY = "statpal_later_session_start"

#: THE ONE BAND of the #9588 hold. Three readers and one writer bound it here:
#: the writer holds only while StatPal's start is at most this far after the
#: row's own, the promoter keeps revisiting a stamped row for this long, and
#: both reader halves honour the stamp inside it. So every stamp the writer
#: writes is one the readers honour for as long as it is live.
#:
#: MEASURED, production 2026-09-29 22:05Z, over the 37 rows the #9588 census
#: found (venue-stamped, StatPal start more than the margin later, 35 days):
#: the largest gap is 34.66h (15309330, Polymarket 05:20Z 9/10 → StatPal 16:00Z
#: 9/11), and 9 of the 37 exceed 24h (26.0–34.66h). The band was 24h, so on
#: those nine a held row read "No result reported" once its venue stamp aged out
#: while StatPal's session was still ahead. 48h is the largest gap with half
#: a day to spare.
#:
#: RE-MEASURED 2026-09-30 14:15Z against StatPal's CURRENT fixtures, not the
#: start the anchor recorded at link time: 45 venue-stamped StatPal-anchored
#: tennis rows over 8 days, gaps to 54.7h on matches StatPal reports finished
#: and 69.0h on four Beijing doubles (Kalshi 05:00Z 9/29, StatPal 02:00Z 10/2).
#: 48h failed OPEN on five of the six Beijing rows still to be played. 96h is
#: the largest gap with a day to spare.
STATPAL_LATER_SESSION_HORIZON = timedelta(hours=96)


def statpal_later_session_value(statpal_start) -> str:
    """The stored form: UTC ``isoformat``, which the SQL half compares as text."""
    return statpal_start.astimezone(timezone.utc).isoformat()


def stamp_statpal_later_session(sources, statpal_start):
    """A NEW sources dict carrying the hold, or the original when it already does.

    A new object, because an in-place JSONB change is invisible to the ORM
    (gotcha #4). The original when nothing changes, so a held row costs one
    write when it is first held and none on the passes after.
    """
    value = statpal_later_session_value(statpal_start)
    if isinstance(sources, dict) and sources.get(STATPAL_LATER_SESSION_KEY) == value:
        return sources
    updated = dict(sources or {})
    updated[STATPAL_LATER_SESSION_KEY] = value
    return updated


def clear_statpal_later_session(sources):
    """A NEW sources dict without the hold, or the original when it has none."""
    if not isinstance(sources, dict) or STATPAL_LATER_SESSION_KEY not in sources:
        return sources
    updated = dict(sources)
    updated.pop(STATPAL_LATER_SESSION_KEY, None)
    return updated


# ── The receipt the hold leaves when it releases a row (#9613, CERT-3811) ────
#
# The clock above is only computable while the row is a hold candidate, and a
# candidate has no play on it. So the first StatPal score or period on a
# released row ended the clock: the staleness arm fell back to the venue stamp,
# 21h or more before the session, and suspended a match being played. CERT-3811
# reproduced it one hour into the session with ``period='1st Set'``.
#
# When the task releases a row onto StatPal's clock it writes this receipt, and
# after play arrives the staleness arm reads the clock from it. It is honoured
# only where the clock itself would be: the row's start is still the venue
# stamp, it still carries the same StatPal fixture, the start sits inside the
# hold's band, and it has arrived. A string, like the hold's stamp, because
# several readers walk every key of ``win_probability_sources`` and a string is
# the shape they already pass over.
STATPAL_RELEASED_SESSION_KEY = "statpal_released_session"


def statpal_released_session_value(statpal_start, statpal_fixture_id) -> str:
    """The stored form: ``<UTC isoformat>|<StatPal fixture id>``."""
    return (
        f"{statpal_later_session_value(statpal_start)}|"
        f"{str(statpal_fixture_id or '').strip()}"
    )


def stamp_statpal_released_session(sources, statpal_start, statpal_fixture_id):
    """A NEW sources dict carrying the receipt, or the original when it already does."""
    value = statpal_released_session_value(statpal_start, statpal_fixture_id)
    if isinstance(sources, dict) and sources.get(STATPAL_RELEASED_SESSION_KEY) == value:
        return sources
    updated = dict(sources or {})
    updated[STATPAL_RELEASED_SESSION_KEY] = value
    return updated


def statpal_released_session_clock(
    sources, commence_time_source, statpal_fixture_id, commence_time, now
):
    """StatPal's start from the release receipt, when it still counts, else None.

    Play on the row does not end it: play is what a released session brings.
    Everything else that ends the hold's clock ends this one, through the same
    predicate (:func:`statpal_later_session_clock`): a better source rewriting
    the start, the StatPal id gone, a start outside the band. A receipt for a
    different fixture, or a start not yet reached, is no receipt. Fails CLOSED
    to None on every unreadable input, so the row keeps its own start.
    """
    raw = sources.get(STATPAL_RELEASED_SESSION_KEY) if isinstance(sources, dict) else None
    if not isinstance(raw, str) or now is None:
        return None
    stamp, sep, fixture = raw.rpartition("|")
    if not sep or not fixture or fixture != str(statpal_fixture_id or "").strip():
        return None
    try:
        start = datetime.fromisoformat(stamp)
    except (ValueError, TypeError):
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    try:
        clock = statpal_later_session_clock(
            commence_time_source, statpal_fixture_id, False, commence_time, start
        )
        if clock is None or clock > now:
            return None
    except TypeError:
        return None
    return clock


def statpal_later_session_pending(sources, commence_time, now) -> bool:
    """The row carries a live #9588 hold: StatPal's session is still ahead.

    :func:`~app.utils.event_rails.statpal_later_session_rows` is the SQL half
    and must agree. Fails CLOSED to "no hold" on every unreadable input, so a
    bad value can only leave the row where the clock alone puts it.
    """
    return statpal_later_session_pending_start(sources, commence_time, now) is not None


def statpal_later_session_pending_start(sources, commence_time, now):
    """StatPal's start while the #9588 hold is live, else None.

    The one parse behind :func:`statpal_later_session_pending`, so the start a
    reader is shown and the hold that decides ``started_without_result`` can
    never disagree about whether the stamp counts.
    """
    if now is None or commence_time is None:
        return None
    raw = sources.get(STATPAL_LATER_SESSION_KEY) if isinstance(sources, dict) else None
    if not isinstance(raw, str):
        return None
    try:
        start = datetime.fromisoformat(raw)
    except (ValueError, TypeError):
        return None
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    try:
        if (
            commence_time >= now - STATPAL_LATER_SESSION_HORIZON
            and now < start <= now + STATPAL_LATER_SESSION_HORIZON
        ):
            return start
    except TypeError:
        return None
    return None


def served_commence_time(status, commence_time, sources, now):
    """The start a reader is shown: StatPal's, while a ``scheduled`` row is held.

    #9634. The hold (#9613) stopped a held row reading "No result reported", and
    the page then printed the venue stamp as its start: ``/events/15320754`` on
    2026-09-29 read "Pregame" beside **Sep 28, 10:00 PM PDT** — Kalshi's expiry
    hour (gotcha #14), seventeen hours before the 02:00Z session StatPal has the
    match in. Every client prints ``commence_time`` as the start and counts down
    to it, so serving StatPal's start there is what turns the header and the
    cards into "Starts in …" without a new key for web and iOS to learn.

    SERVE-ONLY. The column keeps the venue stamp: matching and the promoter read
    it, and the hold itself is defined against it. ``scheduled`` only, so no
    live/finished row — and none of the flow sentinel's live or settled limbs —
    ever sees a moved start. When the stamp lapses (StatPal's start arrives, or
    the task clears it) the row serves its stored start again.
    """
    if status != "scheduled":
        return commence_time
    held = statpal_later_session_pending_start(sources, commence_time, now)
    return held if held is not None else commence_time


# ── WHEN DID THIS FINISHED GAME END? (D109) ──────────────────────────────────


def statpal_end_time(event):
    """StatPal's own observed end time, from the column or the JSONB mirror.

    The only end time on an event that a source actually WATCHED, which is why
    it outranks everything below it. Returns None when StatPal never reported
    one — which, measured on production 2026-09-10, is every finished row we
    have (see :func:`finished_event_end_time`).
    """
    column = getattr(event, "statpal_end_time", None)
    if column:
        return column
    sources = getattr(event, "win_probability_sources", None) or {}
    raw = sources.get("statpal_end_time")
    if raw:
        try:
            return datetime.fromisoformat(raw)
        except (ValueError, TypeError):
            return None
    return None


def finished_event_end_time(event):
    """The best available answer to *when did this game end*, or None.

    ``statpal_end_time`` first — an observation — then ``completed_at``.

    ═══ WHY THE FALLBACK EXISTS, MEASURED ═══

    A results list is read from the top for the thing that JUST happened, so it
    must be ordered by the END of a game. The /sports Finished section could not
    be: the only end time in the feed payload came from StatPal, and on
    production (2026-09-10, the 36 hours around the NFL opener) StatPal had
    supplied one for **0 of 116** finished events, by column and by JSONB mirror
    alike. So the key was absent on every finished card and the section fell back
    to ordering by ``commence_time`` — the wrong end of the game.

    What that cost, at T+30 on the NFL season opener (03:56Z): the final had
    ENDED at 03:26:32Z, more recently than anything else on the board, but had
    STARTED at 00:20Z, behind eight MLS/Copa fixtures that kicked off ten minutes
    later and finished fifty minutes earlier. Ordered by start it was 6th; the
    section's cap is 4, so the biggest final of the night was not on the page.
    Ordered by end it is 1st. ``completed_at`` is present for **116 of 116** of
    those rows, so the fallback is not a partial improvement — it is the whole
    population.

    ═══ AND WHY completed_at IS SECOND, NOT FIRST ═══

    It is a backend processing timestamp, not a whistle (gotcha #22, and this
    module's own opening docstring): it is wrong by however long the writer took
    to notice. Two consequences a caller must plan for, neither of which is a
    reason to prefer the start time:

    * It can be BATCHED. Three MLS rows on 2026-09-10 share
      ``04:45:41.647571`` to the microsecond — one sweep closing several games at
      once — so ties are real and an order within a tie is arbitrary. Sort
      callers should break ties on ``commence_time`` descending rather than let
      the batch decide.
    * It is LATER than the true finish, never earlier, and by a variable margin.
      That is tolerable for ordering, where only the relative order matters, and
      it is NOT tolerable for anything that renders the value as a time to a
      reader. This function is for ordering; do not print its result as "ended
      at" without saying which of the two it came from.
    """
    observed = statpal_end_time(event)
    if observed:
        return observed
    return getattr(event, "completed_at", None)


# ══ THE STATE LADDER (live/048 — EVENT-GRAPH-DOCTRINE §R) ════════════════════
#
#   authority state  >  venue settlement  >  scores  >  (never) price
#
# Read it as an ORDER OF ENTITLEMENT: what a signal is allowed to conclude about
# an event's state, strongest first.
#
#   1. AUTHORITY STATE — the schedule-of-record's own status feed (ESPN for the
#      major leagues, college, and — since lane1/057 anchored every US Open row
#      — tennis; DataGolf for golf). It is the only thing entitled to say a
#      match is over, because it is the only thing that WATCHES the match.
#      Doctrine rule 3 in one line.
#   2. VENUE SETTLEMENT — a venue paying out is a statement of record. Not the
#      price: the SETTLEMENT. Doctrine rule 8 gives the venue authority-of-last-
#      resort for the categories no schedule source covers (esports, table
#      tennis, ITF), and a settled Kalshi market is that authority speaking.
#   3. SCORES — a score feed reporting a result. Weaker than an authority
#      because a scoreboard lags and can carry a partial line, but it is still
#      somebody REPORTING ON the game.
#   4. PRICE — NEVER. A venue quotes a fixture whenever it will take the other
#      side of the bet: before the first serve, through a rain suspension, and
#      long after the players have left the court. So "Kalshi ticked two minutes
#      ago" answers *is this market open?*, never *is this game being played?*
#
# ── AND WALL-CLOCK IS NOT ON THE LADDER AT ALL ──
#
# The staleness nets reason from elapsed time and silence. Silence is weaker
# than the weakest rung: it is the ABSENCE of every signal above, and absence
# cannot end a match. So a staleness net may no longer write a terminal state.
# It writes :data:`EVENT_SUSPENDED`, which asserts nothing about the outcome.
#
# WHY THIS RULE EXISTS, MEASURED (CERT-752, production 2026-09-02). Six US Open
# matches read ``status='live'`` while carrying a ``completed_at``. All six were
# SUSPENDED mid-match — ESPN had them scheduled to resume that afternoon and our
# own scores were 0-1, 2-1, 1-2, 0-0, not one a legal completed tennis result.
# Removing venue ticks from the staleness evidence (below) is correct and it was
# not enough: with the ticks gone the next transition pass found no admitted
# snapshot, took the wall-clock fallback, wrote ``closed``, and resolved the
# prediction-market blend to 1.0/0.0 **off the partial score**. Every client
# renders ``closed`` as Final. That is a false LIVE traded for a false FINAL,
# and the false Final is the worse of the two: it grades.

#: The non-terminal state a staleness net writes when the clock has run out and
#: NO rung of the ladder has spoken. It is the ladder's SILENCE state — read it
#: as *"nothing that watches this match has said it ended"*, which is the honest
#: description of both a rain delay and a fixture whose only ever source went
#: dark. It deliberately asserts nothing about the outcome, so every query that
#: means "settled" excludes it by construction rather than by remembering to.
#:
#: First rung of the ladder live/044 asked for (``scheduled|live|suspended|
#: final``). ``Event.status`` is a bare ``String(20)`` with no CHECK constraint
#: and no enum, so the vocabulary widens without a migration — but it widens
#: HONESTLY: every consumer that had to learn the word is edited in this change,
#: and :func:`authority_may_settle` / :func:`play_resumes` are the two doors out
#: so the state can never become a terminal one by accident.
#:
#: ── §R, AMENDMENT (CERT-786): A STATE NOBODY CAN REACH IS NOT A BETTER LIE ──
#:
#: The paragraph above claimed "every consumer that had to learn the word is
#: edited in this change" and it was not true. The SETTLEMENT consumers had been
#: edited; the RETRIEVAL consumers had not. ``routes/feed.py`` and
#: ``routes/events.py`` each enumerated ``live | scheduled | completed |
#: closed``, so the moment a staleness net wrote this value the match stopped
#: printing a false Final and stopped being reachable at all — Discover, the
#: Sports list and search each dropped it silently, and My Stuff filed the
#: pinned copy under Upcoming.
#:
#: **A new state in a vocabulary is not shipped when the producer writes it. It
#: is shipped when every consumer that DISPATCHES on that vocabulary has been
#: shown the word.** Producing a truer value into readers that drop it converts
#: a display defect into an absence, and absence is the one defect class users
#: cannot report: there is no card to screenshot.
#:
#: The distinction that makes this tractable is between the two kinds of
#: consumer, and it is not "settlement vs display":
#:
#:   * queries meaning **"is this settled?"** must keep excluding it, and do so
#:     by construction via :data:`SETTLED_STATUSES` — nothing to edit;
#:   * queries meaning **"what is there to show?"** must include it, and each
#:     one is a hand-written literal list that has to be found.
#:
#: The second kind is why this cost a cert. When adding the next state, grep for
#: the enumerations that contain ``"scheduled"`` — those are the retrieval
#: surfaces, and they are the ones that will not fail loudly.
EVENT_SUSPENDED = "suspended"

#: Terminal. Something with standing said this event is over. ``completed`` is
#: the authority's word, ``closed`` the venue/scores word; both mean Final to
#: every client, which is exactly why staleness may no longer write either.
SETTLED_STATUSES = frozenset({"completed", "closed"})

#: States a TERMINAL verdict may be written onto. ``suspended`` is in the set —
#: that is the whole point of it being non-terminal: the authority's ``post``
#: settles a suspended match the moment it reports one, with no intermediate
#: hop back through ``live``.
SETTLEABLE_STATUSES = frozenset({"live", EVENT_SUSPENDED})

#: The one extra state a terminal verdict may be written onto, and ONLY for a
#: caller that has earned it by asking :func:`authority_may_settle` with
#: ``allow_unstarted=True``. See that function for why ``scheduled`` is not in
#: :data:`SETTLEABLE_STATUSES` and must never be moved into it (#5501).
UNSTARTED_SETTLEABLE_STATUSES = frozenset({"scheduled"})

#: Rows the ESPN backfills must still be able to REACH — the ones whose record
#: is incomplete and might yet be completed: a missing ``espn_id``, a missing
#: box score, a missing win-probability history. #3790.
#:
#: 🔴 THIS IS NOT :data:`SETTLED_STATUSES`, AND THE DIFFERENCE IS THE BUG. The
#: backfills all keyed their eligibility on ``["completed", "closed"]``, which
#: asks *"has something declared this final?"*. That is a READER-facing
#: question — it is what a client needs in order to draw a Final. The backfills
#: are not readers. The question they mean to ask is **"do we still owe this row
#: a result?"**, and on that question the two sets point opposite ways: a
#: ``suspended`` row is precisely one we have ADMITTED we cannot score, so it is
#: the row that most needs the authority, and it was the only one the authority
#: could not see.
#:
#: The note above :data:`EVENT_SUSPENDED` warned that adding a state means
#: hunting hand-written literal lists, and named the retrieval surfaces —
#: *"what is there to show?"* — as the ones that will not fail loudly. These are
#: a third kind it did not name, and they are quieter still: a retrieval surface
#: that omits a row renders a visibly missing match, while a backfill that omits
#: one simply never fills it in and reports a clean run either way (gotcha #53).
#:
#: 🔴 WHY IT IS URGENT RATHER THAN TIDY, and the part to carry: #3780's repair
#: moves a measured **8,279** result-less rows ``closed`` → ``suspended`` in one
#: sweep (population re-measured by live/091 on production at 2026-09-07 05:35Z;
#: they span 2026-08-24 → 2026-09-03). Every one of them is reachable by these
#: backfills TODAY as ``closed`` and would have stopped being reachable the
#: moment that sweep ran. Note also that they cannot fall back on the resume arm
#: in ``espn_sync``: that arm is bounded by ``SUSPENDED_RESUME_WINDOW`` (48h) and
#: the whole cohort is weeks past it. The backfills are their ONLY door.
#:
#: Deliberately NOT spent on the ``un-settle`` repairs that hunt bogus settled
#: rows, nor on the sport-key discovery scan. Those two really do mean
#: :data:`SETTLED_STATUSES`: you cannot un-settle a row that is not settled.
AUTHORITY_BACKFILL_STATUSES = frozenset(SETTLED_STATUSES | {EVENT_SUSPENDED})

#: The same set rendered for an ``IN`` clause spelled in raw SQL, so the ORM
#: sites and the ``text()`` site cannot drift into two answers about who is
#: eligible. Same shape as :data:`_VENUE_SOURCE_SQL_LIST` below; sorted so the
#: emitted SQL is stable across processes, and safe to interpolate because
#: every member is a literal defined in this module.
AUTHORITY_BACKFILL_STATUS_SQL = ", ".join(
    f"'{s}'" for s in sorted(AUTHORITY_BACKFILL_STATUSES)
)

#: States that "this is being played right now" promotes back to ``live``.
#: ``suspended`` is in the set for the same reason: play resuming after a rain
#: delay is the ordinary case this state exists to survive.
RESUMABLE_STATUSES = frozenset({"scheduled", EVENT_SUSPENDED})

#: The RECENT rail's vocabulary — "what has already happened and is worth
#: showing", which is a DIFFERENT question from :data:`SETTLED_STATUSES`' "what
#: has a verdict". A list, not a frozenset, because it is spent on ``IN`` and
#: the emitted SQL should be stable across processes.
#:
#: 🔴 WHY ``suspended`` IS HERE, live/056. The note above says the retrieval
#: surfaces are the hand-written literal lists and that they will not fail
#: loudly. Two of them were still missed after CERT-786 swept the feed and
#: ``GET /api/events``: the league page's RECENT RESULTS rail
#: (``league_futures.recent_results_query``) and the team page's recent games
#: (``teams``). A suspended match is in NEITHER of those pages' rails — the
#: other rail on both pages is ``live``/``scheduled`` gated on
#: ``commence_time >= now - 2h``, and a match is suspended precisely because
#: hours have passed since it started. So the match does not appear on its own
#: league page or on either team's page at all. Vanishing is a worse answer to
#: "where did my match go" than the false Final live/048 removed, which is the
#: exact sentence :data:`EVENT_LIST_DEFAULT_STATUSES` was written to stop being
#: true a second time.
#:
#: 🔴 AND IT RIDES THE RECENT RAIL RATHER THAN THE UPCOMING ONE, which is the
#: half worth arguing rather than asserting.
#: ``eventState.eventSectionKey`` buckets ``suspended`` with ``live`` on the
#: surfaces that GROUP events, and that is right there: those three buckets
#: answer "has this happened yet?". These two rails are not those buckets. They
#: are a time-ordered pair, and the upcoming rail's ``now - 2h`` floor would
#: exclude essentially every suspended row while the recent rail's lookback is
#: the same shape as the finished window ``event_list_window_condition`` already
#: gives it — so it ages off exactly where the Final it replaced would have,
#: rather than sitting on an open floor forever.
#:
#: The rail's TITLE says "Recent Results" and a suspended match has none. The
#: card corrects it in the only place a reader looks: both pages render the
#: shared card, which prints ``No result reported · last score 1-2`` and
#: suppresses the chips, the bar and the projection (CERT-799). A rail heading
#: over a card that states its own state is not the lie; an absent match is.
RECENT_RAIL_STATUSES = ["completed", "closed", EVENT_SUSPENDED]

#: How long after its own ``commence_time`` a ``scheduled`` row is still
#: plausibly about to start.
#:
#: It is the grace the upcoming rails already spend — ``now - 2h`` was written
#: as a bare literal in ``league_futures.upcoming_games_query`` and again in
#: ``teams``, and the number is the same claim in both: a row whose kickoff is
#: within this of now may still be a fixture that has not quite begun, because
#: nothing writes ``live`` the instant the first ball is bowled. Named so the
#: two rails and the guard can spend ONE number, since the invariant below is
#: stated in terms of it and a copy would let the two halves disagree about
#: where the boundary is.
UPCOMING_GRACE = timedelta(hours=2)


# ── The authority's "not started", as the clock predicates read it (#9195) ──
#
# Written by ESPN's live pass into the `win_probability_sources` JSONB mirror
# while ESPN reports an anchored row as not begun (#5324 / CERT-2777; the WHY
# of the key, the column and the TTL is in `espn_helpers`, which re-exports
# these names). Defined HERE because the rail predicates below must read it and
# `espn_helpers` already imports this module.
ESPN_NOT_STARTED_KEY = "espn_not_started_at"
_ESPN_LIVE_BEAT_SECONDS = 60
_AUTHORITY_NOT_STARTED_MISSED_PASSES = 15
AUTHORITY_NOT_STARTED_TTL = timedelta(
    seconds=_ESPN_LIVE_BEAT_SECONDS * _AUTHORITY_NOT_STARTED_MISSED_PASSES
)
#: How far past its own listing a row's "not started" stamp still moves it off
#: the no-result class (#9195). The writers only visit a `scheduled` row inside
#: the promoter's 24h window, so a fresh stamp older than this cannot be written
#: today; the bound exists so the SQL half has an index range to walk, and the
#: Python half applies the same bound so the two cannot disagree.
AUTHORITY_NOT_STARTED_HORIZON = timedelta(hours=24)


def authority_not_started_fresh(sources, now, ttl=AUTHORITY_NOT_STARTED_TTL) -> bool:
    """The authority said within ``ttl`` that this row has not begun.

    Only the stamp: no play-evidence clause (`espn_helpers.
    authority_not_started_holds` adds that for the promoter). Fails CLOSED to
    "no statement" on every unreadable input — absent key, non-string,
    unparseable, a stamp from the future — so a corrupt value can only leave a
    row where the clock alone would put it. :func:`authority_not_started_rows`
    in `event_rails` is the SQL half and must agree with this one.
    """
    if now is None:
        return False
    raw = (sources or {}).get(ESPN_NOT_STARTED_KEY) if isinstance(sources, dict) else None
    if not isinstance(raw, str):
        return False
    try:
        stamped = datetime.fromisoformat(raw)
    except (ValueError, TypeError):
        return False
    if stamped.tzinfo is None:
        stamped = stamped.replace(tzinfo=timezone.utc)
    try:
        age = now - stamped
    except TypeError:
        return False
    return timedelta(0) <= age <= ttl


def started_without_result(status, commence_time, now, sources=None) -> bool:
    """Has this row's kickoff passed while it still claims to be a fixture?

    🔴 THE THIRD STATUS THROUGH THE SAME HOLE — #3211, lane1/134.

    :data:`RECENT_RAIL_STATUSES`' note above records ``suspended`` falling
    between a league page's two rails and appearing on it NOWHERE. The note
    fixed ``suspended`` and left the structure that produced it, so the same
    page had the same hole one status over, and much wider: **171 US Open
    matches** (99 ATP, 72 WTA, measured on production 2026-09-05) were on
    ``/sports/tennis_atp``, ``/sports/tennis_wta`` and the two ``/sport/tennis``
    league pages on neither rail and in no list, for the whole fortnight.

    The mechanism is the one live/056 named and did not close. Every surface
    that splits events in two asks the pair:

        upcoming  ``status IN (live, scheduled)`` AND ``commence >= now - 2h``
        recent    ``status IN (completed, closed, suspended)`` AND a lookback

    and a ``scheduled`` row more than two hours past its own kickoff answers
    NEITHER: the upcoming rail drops it on the clock, the recent rail drops it
    on the status. Nothing ages it into view — the lookback only ever moves
    away from it — so the row is unreachable permanently rather than briefly.

    ── WHY THE ROWS SIT IN THAT STATE, WHICH IS A DIFFERENT BUG ──

    All 171 share one signature: 100% ``commence_time_source = kalshi_ticker``
    and 100% ``commence_time`` at exactly ``00:00:00Z``. That is gotcha #14 — a
    Kalshi row's ``commence_time`` is the ticker-derived CLOSE date, not the
    start — so the row sits in Upcoming until 02:00Z of its own day and then
    falls through. It stays ``scheduled`` because tennis has no ESPN anchor at
    all (#2700), so 70% of past Kalshi-derived tennis rows never reach a settled
    state. **Both of those are real and neither is this function.** They are
    #2693 and #1946, and they would each leave the other's damage in place: fix
    the settlement hole and the rail gap still swallows every row that has not
    settled yet; fix the rail gap and the row is reachable and honest about
    having no result. Reachable-and-honest is a page; absent is not.

    ── WHAT THIS PREDICATE IS FOR ──

    It is the RAIL question — "has this row's own clock run out?" — and it is
    deliberately not a claim about the outcome, the score, or whether anybody
    played. ``suspended`` says a source watched and stopped; this says nothing
    watched at all. To a reader those are the same sentence, which is why the
    surfaces render them identically (``eventState.SUSPENDED_LABEL``,
    "No result reported") and why this rides the recent rail for the reason
    :data:`RECENT_RAIL_STATUSES` gives verbatim: the upcoming rail's grace
    excludes it by construction, and the recent rail's lookback ages it off
    exactly where the Final it never got would have.

    ``None`` for either time is False. A row we cannot place on the clock is a
    row we have no standing to move off the schedule — the same rule
    :func:`is_retired_event_status` applies to an unrecognised status.

    ``sources`` is the row's ``win_probability_sources``; a fresh authority
    "not started" stamp in it answers False (#9195, below). Callers that omit it
    get the clock-only answer they always had.
    """
    if status != "scheduled":
        return False
    if commence_time is None or now is None:
        return False
    # #9195: THE AUTHORITY OUTRANKS THE CLOCK HERE TOO. A game ESPN still lists
    # as not begun — a rain delay before first pitch, BAL @ NYY 15319530 on
    # 2026-09-27, still `pre` three hours past its 17:05Z listing — has not run
    # out of clock; it is late. Read as "started without a result" it printed
    # "No result reported" and sank to the bottom of search. The stamp is
    # refreshed every live pass while ESPN says so and expires after
    # AUTHORITY_NOT_STARTED_TTL, so a row ESPN stops reporting falls back to the
    # clock within fifteen minutes: bounded, never a new way to strand a row.
    try:
        if commence_time >= now - AUTHORITY_NOT_STARTED_HORIZON and (
            authority_not_started_fresh(sources, now)
        ):
            return False
        # #9613: nor has a venue-stamped row whose own StatPal schedule puts it
        # in a later session. `transition_event_statuses` holds it `scheduled`
        # (#9588) and records why on the row; without this it read "No result
        # reported" from its venue stamp + 2h until StatPal's start.
        if statpal_later_session_pending(sources, commence_time, now):
            return False
        return commence_time < now - UPCOMING_GRACE
    except TypeError:
        # 🔴 #6057. A tz-naive `commence_time` against a tz-aware `now` raises
        # rather than compares, and until this predicate had its first
        # executable caller nothing could discover that: it shipped as the
        # canonical answer to "has this row's clock run out?" with ZERO
        # consumers, so every input it had ever seen was one a test chose.
        # Serving it from `_format_event` put real rows through it and two
        # fixtures in `test_events_list_blank_cards_3016` went from passing to
        # TypeError — a 500 on the event payload, not a wrong flag.
        #
        # FAIL CLOSED, and not as a new decision: this is exactly what
        # `lifecycle.live_start_satisfied` does with the same comparison and
        # says why — an uncomparable time cannot PROVE anything about the
        # clock, so the honest answer is the one that claims nothing. The
        # alternative, coercing a naive value to UTC, would invent an offset
        # the row never stated and could move a card by hours.
        return False


def authority_not_started_past_schedule(status, commence_time, now, sources=None) -> bool:
    """The scheduled start has passed AND the authority still says play has not begun.

    #9968. BOS @ NYY 15321907, Wild Card G2, 2026-10-01: listed 00:00Z, read
    "Started" at 00:07Z, first pitch ≈00:15Z. The web badge
    knows only that the listed time passed (#6031), and inside
    :data:`UPCOMING_GRACE` ``started_without_result`` is ``false`` whether or
    not ESPN has spoken, so the served payload could not tell "late" from
    "under way". The fact already exists on the row: ESPN's live pass stamps
    :data:`ESPN_NOT_STARTED_KEY` every 60 s on a past-kickoff row it still reads
    ``pre`` (#5324, refreshed per CERT-2782). This publishes it.

    The same stamp, horizon and fail-closed reader the #9195 clause of
    :func:`started_without_result` spends, so the two keys can never disagree:
    past the grace this is True exactly where that hold makes the row's
    ``started_without_result`` False.

    Only a ``scheduled`` row whose start has PASSED: the stamp is also written
    on future-dated rows (tennis, measured 2026-10-01 00:51Z), and "not started"
    before the start is no news. Fails CLOSED on every unreadable input, so a
    bad value can only leave the page on the word the clock alone gives it.
    """
    if status != "scheduled" or commence_time is None or now is None:
        return False
    try:
        return (
            now - AUTHORITY_NOT_STARTED_HORIZON <= commence_time <= now
            and authority_not_started_fresh(sources, now)
        )
    except TypeError:
        # #6057's naive-vs-aware comparison: an uncomparable time proves nothing.
        return False


#: RETIRED. The row is still in the table and is still addressable by anything
#: that keys on its id — an admin page, a backfill, a foreign key — and it is
#: NOT part of the schedule any reader should be shown.
#:
#: Both words are already written by shipped code and both already have rows:
#:
#:   ``merged``  ``routes/admin_backfill_linkage.py`` —
#:               ``UPDATE events SET status = 'merged' WHERE id = :orphan_id``,
#:               stamped on the loser of a duplicate pair once its markets have
#:               been moved onto the row that keeps them.
#:   ``voided``  the event never happened and never will.
#:
#: 🔴 WHY THIS SET EXISTS, lane1/132. Every LIST-shaped surface reaches events
#: through a hand-written status ALLOWLIST — :data:`EVENT_LIST_DEFAULT_STATUSES`,
#: ``_SEARCH_STATUSES``, ``_SEARCH_STARTED_STATUSES``, :data:`RECENT_RAIL_STATUSES`
#: — so all four have excluded these two words since the day they were written,
#: by omission rather than on purpose. The BY-ID read had no such gate at all:
#: ``GET /api/events/{event_id}`` selected on the primary key and served whatever
#: came back. So a row could be marked retired and its page kept rendering, fully
#: dressed, with a price and a chart on it.
#:
#: That is the general clause, and it is the mirror image of the one
#: :data:`EVENT_SUSPENDED` is written under. There, a new word in the vocabulary
#: was not shipped until every consumer had been shown it. Here, a word means
#: "stop showing this" and is not shipped until every consumer that can reach a
#: row WITHOUT consulting the vocabulary has been taught to ask. An allowlist
#: asks by construction; a primary-key lookup never asks at all.
#:
#: A frozenset because it is spent on membership, never on ``IN`` — the surfaces
#: that emit SQL are allowlists and must stay allowlists. Widening this set is
#: not how a status gets hidden from a list; a status is hidden from a list by
#: not being in that list's allowlist, which is already true of anything new.
RETIRED_STATUSES = frozenset({"merged", "voided"})


#: The terminal :data:`EVENT_SUSPENDED` becomes when NOTHING CAN EVER REACH THE
#: ROW AGAIN. Named rather than inlined because it is the single line decision
#: D-live176 changes: option B (a new ``abandoned`` word) is this constant and a
#: vocabulary rollout, option A is this constant as it stands.
#:
#: ``voided`` is chosen over a new word for the reason :data:`RETIRED_STATUSES`
#: gives in full: it is already in that set, so every by-id read that consults
#: the vocabulary already hides it and every list-shaped surface already excludes
#: it by allowlist. Nothing has to be taught a word — which is the precondition
#: that §R's amendment above says a new state is not shipped without.
UNREACHABLE_SUSPENDED_TERMINAL = "voided"

#: How long past :data:`~app.tasks.espn_sync.SUSPENDED_RESUME_WINDOW` a suspended
#: row must sit before the last door is agreed to be shut.
#:
#: THE FLOOR IS DERIVED FROM THE RESUME WINDOW, NEVER RESTATED. Both doors out of
#: ``suspended`` are bounded by that same 48h — ``_settle_authority_stragglers``
#: (``AUTHORITY_STRAGGLER_LOOKBACK``, whose own comment says the two arms
#: deliberately share the number) and the ``suspended → live`` arm — so the
#: instant a row passes it, neither can select the row again for the rest of
#: time. This margin is the slack on top: a full day in which a stalled beat, a
#: long release, or a queue backlog can still get a late pass in. Sized off the
#: ENFORCED bound (the 48h in the two WHERE clauses), not off the 60s cadence
#: that happens to drive them.
UNREACHABLE_SUSPENDED_MARGIN = timedelta(hours=24)


#: The one ``commence_time_source`` whose ``external_id`` is not a door out of
#: ``suspended``. Named rather than inlined because the relaxation below is
#: scoped to this exact word and to nothing else.
ODDS_API_COMMENCE_SOURCE = "odds_api"


def _provider_id_present(provider_id) -> bool:
    """Is this column carrying an id at all? Empty string is not an id."""
    return provider_id is not None and str(provider_id).strip() != ""


def _odds_api_external_id_is_inert(commence_time_source, market_anchored) -> bool:
    """Is a PRESENT ``external_id`` incapable of reaching this row? (#6347)

    :func:`suspended_row_is_unreachable` refuses any non-empty provider id, and
    for ``espn_id`` and ``statpal_fixture_id`` that is exactly right — both
    dereference to a feed that can still speak. ``external_id`` was swept into
    the same test and it does not belong there, because the writer that puts a
    row into ``suspended`` in the first place is the one that stamped it.

    🔴 THE ROWS ARE REFUSED FOR HOLDING AN ID THAT CANNOT REACH THEM, and the
    docstring above already contains the proof: ``odds_polling``'s scores path
    "write[s] a terminal only ``if event.status == 'live'``, so neither is a
    door out of ``suspended`` at all". Measured on production 2026-09-15 —
    ``suspended`` + a present ``external_id`` + no ``espn_id`` + no
    ``statpal_fixture_id`` + no score + no ``completed_at`` past the floor is
    **711 rows, every single one of them ``odds_api``**. Not one Kalshi or
    Polymarket row is in the population, which is why this is a test on a named
    provenance and not a general widening: nothing else NEWLY matches.

    TWO CONDITIONS, BOTH REQUIRED, AND ``market_anchored`` IS THE ONE THAT
    EARNS ITS KEEP. ``polymarket`` (``:1200/:1241/:1425/:1929``) and
    ``kalshi_resolution_sweep`` (``:286``) both admit ``status='suspended'``
    explicitly, so a row carrying one of those markets has a live door however
    it was minted. **150 of the 711 do.** Retiring those would close a door that
    is still open; they are refused here and the caller's SELECT refuses them
    again, because a rule that only ever exists as a WHERE clause is a rule no
    test can put a counter-example to.

    Keyword-only and REQUIRED at the call site, with no default: a caller that
    has not been taught to ask these two questions gets a ``TypeError``, never a
    silently permissive answer. That is the same fail-closed shape the budget
    read and the backup-table gate already use — "the caller is out of date" and
    "the row is genuinely inert" must not look alike.

    The remaining door is the scores fetch itself, which IS keyed on
    ``external_id`` (``odds_polling:1760``) and is bounded by
    ``get_scores(..., days_from=3)``. That bound is a FLOOR question, not an id
    question, and it is answered by the caller deriving its floor from
    :data:`~app.tasks.odds_polling.ODDS_SCORES_LOOKBACK` rather than from the
    resume window alone.
    """
    return (
        commence_time_source == ODDS_API_COMMENCE_SOURCE
        and market_anchored is False
    )


def suspended_row_is_unreachable(
    status,
    commence_time,
    external_id,
    espn_id,
    statpal_fixture_id,
    home_score,
    away_score,
    completed_at,
    anchor_acquirable,
    now,
    floor,
    *,
    commence_time_source,
    market_anchored,
) -> bool:
    """Can anything, ever, change this suspended row again? (#5532/#5130/#6347)

    ``suspended`` is documented above as escapable, and the claim is conditional
    on a precondition it never states: **both doors need something upstream to
    reach the row.** Every writer that can move a suspended row is keyed on a
    provider id, and every one of them is also time-bounded:

      * ``espn_sync._settle_authority_stragglers`` — ``espn_id IS NOT NULL`` and
        ``commence_time >= now - 48h``. It matches on ``espn_id`` ONLY, on
        purpose (its own docstring: name matching here is gotcha #32's class);
      * ``espn_sync``'s ``suspended → live`` resume arm — ``commence_time >=
        now - SUSPENDED_RESUME_WINDOW``, and the play-reporting snapshot it
        needs comes from ESPN or StatPal, i.e. from an anchored row;
      * ``espn_helpers`` / ``espn_tennis_anchor`` — dereference ``espn_id``;
      * ``statpal_sync`` and ``odds_polling``'s scores path — both write a
        terminal only ``if event.status == "live"``, so neither is a door out of
        ``suspended`` at all.

    🔴 ``anchor_acquirable`` IS THE ONE CHANNEL THAT DOES NOT NEED AN ID, AND IT
    IS WHY THIS PARAMETER EXISTS. ``espn_sync._backfill_espn_ids`` is the
    exception to the sentence above: it is the pass that *goes and gets* the
    ``espn_id``, so it selects on ``espn_id IS NULL`` — exactly our rows — with
    **no time window at all**, and #3790 deliberately widened it to admit
    ``suspended`` on the argument that for an unanchored row it is not the best
    door but the ONLY one. Retiring such a row would take it out of
    ``AUTHORITY_BACKFILL_STATUSES`` and make that the last word. It is bounded by
    ``Event.sport_id.in_(espn_sport_ids)`` — the 26 keys of ``ESPN_SPORT_MAPPING``
    — and that bound is the whole of its reach, so the caller passes True for a
    row in one of those sports and this refuses.

    That channel is also ordered ``commence_time DESC`` with a limit, so an old
    row is starved in practice (gotcha #41). **Starved is not unreachable**, and
    the difference is the point: a starving order can be fixed, a retired status
    cannot be re-selected by the pass that would have fixed it.

    MEASURED, production 2026-09-12 (fingerprints ``e48d6a8fe259b231`` /
    ``30e8106636cf022b`` / ``d38af42ed4dd42ed``): 10,704 rows clear the id and
    result tests, of which **111 are in an ESPN-covered sport and are refused
    here**, leaving 10,593. They arrive at ~600/day and run two years deep at the
    tail. **Not one of the 10,704 carries a score, and not one carries a
    ``completed_at``** — 0 on both, so retiring them can destroy no result.
    10,703 of the 10,704 were minted from a venue question
    (``commence_time_source`` ``kalshi`` / ``polymarket`` / ``kalshi_ticker`` /
    ``kalshi_occurrence``); exactly one came from ESPN.

    THE SCORE AND ``completed_at`` TESTS ARE NOT DECORATION. They are measured
    empty today and this predicate is what keeps that true: a row that acquired a
    result between the census and the write is a row something DID reach, which
    refutes the premise directly. They fail closed — anything present, and the
    answer is False.

    ``floor`` is passed in rather than read from a module constant so the caller
    that owns :data:`~app.tasks.espn_sync.SUSPENDED_RESUME_WINDOW` derives it
    from that window and this file never restates the number it must exceed.
    """
    if status != EVENT_SUSPENDED:
        return False
    if commence_time is None or now is None or floor is None:
        return False
    # An empty string is not an id, and a provider that writes one has told us
    # nothing. `or None` would be the terser spelling and would also swallow a
    # literal 0; these columns are strings, but the explicit test says what it
    # means without depending on that.
    for provider_id in (espn_id, statpal_fixture_id):
        if provider_id is not None and str(provider_id).strip() != "":
            return False
    # #6927: ASKED UNCONDITIONALLY, AND THAT IS THE WHOLE FIX.
    #
    # The market question used to be reachable only through the branch below,
    # i.e. only for a row whose `external_id` was PRESENT. A row with no
    # `external_id` was never asked it, so the refusal
    # `_odds_api_external_id_is_inert` exists to make — "a row carrying a
    # polymarket or kalshi_resolution_sweep market has a live door however it
    # was minted" — simply never fired for that arm.
    #
    # It did not leak where it was applied. Measured on production 2026-09-18
    # from the arm's own backup table, `backup_unreachable_suspended_5532`:
    # 13,595 rows retired since 09-13, **7,360 of them carrying markets**, 921
    # carrying an OPEN one — and every single one came through the unguarded
    # arm, 0 through the guarded one. 296 of the 332 retired in the last 24h
    # (89%) were in that class, so it was an ongoing loss and not a historical
    # one. The door was closed at 11:27:08Z while this landed.
    #
    # `is not False` rather than a truth test, mirroring the sibling helper
    # exactly: the keyword is required at every call site with no default, so
    # anything that is not a literal `False` means the caller did not answer the
    # question — and "the caller is out of date" must not look like "the row is
    # genuinely inert". This can only ever refuse MORE rows, never retire one
    # that is refused today, which is the only safe direction for an arm that
    # writes a terminal status.
    if market_anchored is not False:
        return False
    # Kept, not folded into the hoist above. The two are at different layers of
    # one predicate — this one is about what a PRESENT `external_id` can still
    # reach — and collapsing them would leave the surviving test load-bearing
    # for a question it does not name. Same reason the caller asks the screen's
    # WHERE clause a second time here.
    if _provider_id_present(external_id) and not _odds_api_external_id_is_inert(
        commence_time_source, market_anchored
    ):
        return False
    if home_score is not None or away_score is not None:
        return False
    if completed_at is not None:
        return False
    if anchor_acquirable:
        return False
    return commence_time < now - floor


def venue_voided_row_is_retirable(
    status,
    commence_time,
    home_score,
    away_score,
    completed_at,
    now,
    floor,
    *,
    every_market_venue_voided,
    has_graded_outcome,
) -> bool:
    """Has the venue already given its terminal answer for this fixture? (#7035)

    THE SECOND WARRANT FOR THE SAME WRITE, AND IT IS A DIFFERENT QUESTION FROM
    THE ONE ABOVE. :func:`suspended_row_is_unreachable` asks *can anything ever
    reach this row again* and retires on the answer "no". This asks *has the
    thing that would reach it already spoken* and retires on the answer "yes,
    and it said there was no result". Both end at
    :data:`UNREACHABLE_SUSPENDED_TERMINAL`; neither subsumes the other, and
    folding this into the sibling would make that function's name false for
    every row it returned on this ground.

    🔴 IT IS A SEPARATE PREDICATE BECAUSE THE SIBLING STRUCTURALLY CANNOT REACH
    THE FIXTURE #7035 WAS FILED FOR, AND THAT IS MEASURED, NOT ARGUED. Event
    15312871 (Levante v Bilbao, ``soccer_spain_la_liga``, postponed Sep 16) is
    held by the sibling twice over: its four Kalshi legs make it
    ``market_anchored``, and ``soccer_spain_la_liga`` is one of the 26 keys of
    ``ESPN_SPORT_MAPPING``, so ``anchor_acquirable`` refuses it and the caller's
    ``sport_id.notin_(espn_covered_ids)`` screen refuses it again. Opening the
    market door alone would leave the named specimen exactly where it is. Opening
    the ESPN door inside the sibling would widen an arm that has retired 13,595
    rows in five days across all 26 covered sports, on a reachability argument
    that is still true. So the fact gets its own rule, its own population and its
    own refusals, and the sibling is not touched by one row.

    WHY THE SIBLING'S ID AND ANCHOR REFUSALS DO NOT APPLY HERE. Every one of them
    exists to answer "could some writer still arrive with a result for this
    row?" — ``espn_id`` dereferences to a feed that can speak, ``anchor_acquirable``
    is ``_backfill_espn_ids`` going and getting the id, ``market_anchored`` is a
    live venue door. That question is moot once the venue has settled the event
    and declined to grade it: an ESPN backfill that arrives tomorrow and anchors
    this row cannot conjure a result for a match that was not played. The venue's
    word is upstream of all of them, so requiring the row to ALSO be unreachable
    would be requiring evidence for a question this rule does not ask.

    THE REFUSALS IT DOES KEEP, AND WHY EACH IS NOT DECORATION:

    * ``every_market_venue_voided`` — EVERY market on the event, not any. One
      market the capture has not answered, or has answered with
      ``venue_void_checked_at`` (the venue named a result), and this row is not a
      void; it is a row we are mid-way through asking about. Measured at the
      venue on a 14-ticker sample of this exact population: **4 voided, 10
      graded**. A rule keyed on "any leg voided" would retire seven games in ten
      that were played.
    * ``has_graded_outcome`` — asked of our own rows as well as the venue's
      answer, and it is the contradiction test. A graded outcome means a result
      WAS reported and something wrote it down; the void stamp and the grade
      cannot both be right, and when two facts disagree this arm declines rather
      than picks. It is measured empty on the population today, which is what
      makes it cheap to keep and worth keeping: it fails closed on the one state
      that would make a retirement destroy a result.
    * ``home_score`` / ``away_score`` / ``completed_at`` — the sibling's
      evidence-of-a-played-game refusals, kept verbatim for the reason it gives:
      a row that acquired a result between the census and the write refutes the
      premise directly. Measured 0 and 0 across the whole 93-row candidate
      population, and this predicate is what keeps that true.
    * ``floor`` — the same :func:`~app.tasks.espn_sync.unreachable_suspended_floor`
      the sibling derives, PASSED IN rather than restated, and it earns its place
      on its own argument rather than by inheritance: while a row is inside
      ``SUSPENDED_RESUME_WINDOW`` the ``suspended → live`` arm can still re-select
      it, and retiring a row a live arm is about to resume is a race this rule
      would lose. Past the floor no resume arm can select it, so the only writer
      left is this one.

    THE PLAYED CONTROL IS ``status``, AND IT IS THE FIRST TEST FOR A REASON.
    ``suspended`` is what separates a postponed fixture from a played one. On
    production, ``completed`` events hold 2,843 resolved rows with no graded leg
    — "played, we simply have not graded it yet" — identical to this population
    on every other axis. Stamping one of those would put "this game was never
    played" on a game that was. The event status is the only thing that tells
    them apart before the venue is asked, so it is a refusal and not an ordering.

    Both keyword arguments are REQUIRED with no default, and both are tested
    against a literal rather than for truthiness, exactly as the sibling's
    ``market_anchored`` is: a call site that has not been taught to ask these
    questions gets a ``TypeError``, and "the caller is out of date" must never be
    able to look like "the venue voided this fixture".
    """
    if status != EVENT_SUSPENDED:
        return False
    if commence_time is None or now is None or floor is None:
        return False
    if every_market_venue_voided is not True:
        return False
    if has_graded_outcome is not False:
        return False
    if home_score is not None or away_score is not None:
        return False
    if completed_at is not None:
        return False
    return commence_time < now - floor


#: How far into the future a retired row's start must move before the evidence
#: that retired it is agreed to be refuted. Same hour
#: :func:`~app.tasks.espn_sync._is_bogus_future_settled` uses, and for the same
#: reason it gives: it absorbs a settlement/refinement race that nudges a clock
#: forward by minutes. A row this arm revives is dated DAYS out, so the
#: tolerance is never the thing deciding the answer.
RETIRED_REVIVAL_TOLERANCE = timedelta(hours=1)


def retired_row_start_moved_into_future(
    status,
    commence_time,
    now,
    *,
    retired_by_the_arm,
    has_surviving_counterpart,
    tolerance=RETIRED_REVIVAL_TOLERANCE,
) -> bool:
    """Has the evidence that retired this row been refuted by the clock? (#7260)

    :func:`suspended_row_is_unreachable` asks "can anything ever reach this row
    again?" and writes :data:`UNREACHABLE_SUSPENDED_TERMINAL` when the answer is
    no. **That answer was correct when it was given and is not in dispute here.**
    Measured over the arm's own record (``backup_unreachable_suspended_5532``,
    production 2026-09-19): of 13,588 retirements, ``future_dated`` at retirement
    was **0** — every row was genuinely past its own start at the instant it was
    written. This predicate does not second-guess the retirement; it asks the
    only question that arm cannot ask, because the fact it turns on had not
    happened yet: **the start time has since moved into the future.**

    The chain (#4590's class) is that ``commence_time`` was minted as the ingest
    clock rather than the kickoff — the retirement-time values carry non-zero
    seconds (``15:30:20``, ``05:48:19``) where real kickoffs land on ``:00``/
    ``:30`` — so the row was instantly "past", went ``suspended``, and was retired
    by a rule it satisfied on a start that was never a start. A real schedule
    source later corrected the clock. Nothing re-examined the row, because
    ``voided`` is terminal and absorbing, so the correction landed where no
    reader could reach it.

    🔴 ``retired_by_the_arm`` IS A FENCE, NOT BOOKKEEPING, AND THE NUMBER IS IN
    :data:`~app.tasks.espn_sync.UNREACHABLE_SUSPENDED_BACKUP_TABLE`'S OWN
    DOCSTRING. Of 4,320 rows already ``voided`` for entirely unrelated reasons,
    2,544 match the retirement predicate exactly. A revival keyed on the
    predicate — or on ``status == 'voided'`` plus a future clock — would reach
    into that population and resurrect rows this arm never touched, which is a
    bigger defect than the one being undone and would look like a clean rollback
    while doing it. Membership of the arm's own backup table is the only honest
    scope, and the caller establishes it by joining that table rather than by
    re-deriving the rule.

    🔴 ``has_surviving_counterpart`` IS WHERE THIS ARM STOPS AND #2693 STARTS.
    ``test_market_anchored_rows_are_never_retired_6927`` records the standing
    deferral: un-retiring the written rows "is #2693's, and it needs the anchor
    channel (#1946)". That deferral is about rows whose fixture ALSO has a living
    row — there, un-retiring mints a second row for one game (gotcha #32's harm)
    and something has to decide which is canonical, which is exactly what the
    anchor channel is for. **An orphan poses no such question.** With no
    surviving row there is nothing to reconcile against, no canonical choice to
    get wrong, and no twin to create; the fixture is simply absent from the site.
    So this predicate refuses every row with a counterpart and leaves that
    population wholly to lane1 (D39), rather than widening into it.

    Revival is to ``scheduled`` and that is a deliberately BIGGER claim than
    "undo the void", stated rather than slipped in: ``previous_status`` in the
    backup table is ``suspended`` for every one of these rows, and ``suspended``
    is itself off the schedule shelf (#7186), so restoring it would satisfy the
    letter of an undo and leave the games exactly as invisible. The caller owns
    that write; this predicate owns whether it is allowed.

    Fails closed on every input, in the order the cheapest test comes first.
    """
    if status != UNREACHABLE_SUSPENDED_TERMINAL:
        return False
    if not retired_by_the_arm:
        return False
    if has_surviving_counterpart:
        return False
    if commence_time is None:
        return False
    return commence_time > now + tolerance


def row_carries_a_result(home_score, away_score, completed_at) -> bool:
    """Does this row hold a game's outcome?

    The one fact that makes a row irreplaceable. Any of the three present is
    enough: a score without a ``completed_at`` is a game in progress whose
    result is already on the page, and a ``completed_at`` without a score is a
    sport that does not carry one (a fight, a match decided on sets).
    """
    return (
        home_score is not None or away_score is not None or completed_at is not None
    )


def row_carries_an_authority_id(espn_id, statpal_fixture_id) -> bool:
    """Is this row anchored to a schedule source that can still speak for it?

    ``_provider_id_present`` rather than a truth test for the reason it gives:
    a provider that wrote an empty string has told us nothing, and ``or None``
    would also swallow a literal ``0``.
    """
    return _provider_id_present(espn_id) or _provider_id_present(
        statpal_fixture_id
    )


#: How far apart two rows may start and still be PROVED the same fixture, for
#: the one caller that writes a terminal on the answer (#7594, CERT-3213).
#:
#: 🔴 IT IS NOT :data:`~app.tasks.espn_sync.SURVIVING_COUNTERPART_WINDOW`, AND
#: THAT IS THE WHOLE OF CERT-3213's FINDING. That window is ±30h because the
#: revival's screen is asked about rows whose clock was WRONG, and there erring
#: wide costs a REFUSAL — a row stays invisible. Spending the same window on a
#: destructive write inverts the cost, and it sweeps in games that are not
#: duplicates at all.
#:
#: MEASURED ON PRODUCTION 2026-09-21, over 120 days, pairs of rows carrying
#: DISTINCT ``espn_id``s (so provably two real games) with the same two clubs
#: inside 30h:
#:
#:     same orientation (doubleheaders, back-to-backs)   628   min gap  6.00h
#:     reversed orientation (home-and-home)               12   min gap 19.00h
#:
#: An MLB doubleheader's second game is 6h from its first. Under the ±30h
#: window, a resultless id-less second game beside an evidenced first game is a
#: take-back — this arm would delete a real fixture from the site.
#:
#: One hour is six times inside that measured floor, and it costs nothing on the
#: population this arm exists for: all four production specimens share their
#: kickoff to the SECOND (delta 0.000000 on every pair). It is the same hour
#: :data:`RETIRED_REVIVAL_TOLERANCE` uses and for the same reason — it absorbs a
#: settlement/refinement nudge of minutes without ever being the thing that
#: decides the answer.
TERMINAL_TAKEBACK_SAME_START_TOLERANCE = timedelta(hours=1)


def starts_prove_the_same_fixture(
    subject_commence,
    other_commence,
    *,
    tolerance=TERMINAL_TAKEBACK_SAME_START_TOLERANCE,
) -> bool:
    """Are these two rows close enough in time to be one game? (#7594)

    Fails closed on a missing clock: a row whose start we do not know cannot be
    PROVED to be anything, and the caller writes a terminal on this answer.
    """
    if subject_commence is None or other_commence is None:
        return False
    return abs(other_commence - subject_commence) <= tolerance


def revived_twin_may_be_taken_back(
    *,
    retired_by_the_arm,
    has_surviving_counterpart,
    subject_carries_result,
    subject_carries_authority_id,
    a_survivor_proves_the_same_fixture,
    a_survivor_carries_evidence,
) -> bool:
    """Is this revived row the disposable half of a pair a reader can see? (#7594)

    WHAT A READER SEES WITHOUT THIS. ``/search?q=hurricanes``, measured on
    production 2026-09-21 04:1xZ, two adjacent cards for one game:

        15302884  OTHER HOCKEY  Hurricanes / Panthers   "No result reported"
        15312312  NHL           Panthers / Hurricanes   "Sep 20 FINAL 6-3"

    Not a duplicate a reader can shrug off — **the same game contradicting
    itself about whether it has been played.** Three NHL fixtures and one WNBA
    fixture are in that exact shape tonight.

    🔴 THE REVIVAL SCREEN IS ASKED ONCE, AND THAT IS THE STRUCTURAL HOLE THIS
    CLOSES. :func:`retired_row_start_moved_into_future` refuses a revival while
    a surviving row holds the fixture, and since #7594 it asks that question in
    both orientations. But the answer is a fact about the instant of revival: a
    row legitimately revived on Monday as the only card for Friday's game
    becomes a twin the moment a canonical is minted on Thursday, and nothing
    re-asks. The one-shot repair that cleaned the rows the orientation-blind
    screen let out could only reach rows still AHEAD of their kickoff, because
    past kickoff it had no way to say which row was the keeper.

    🔴 THIS PREDICATE IS THAT MISSING ANSWER, AND IT IS EVIDENCE, NOT TIME. The
    keeper is the row that holds something — a result, or an anchor to a source
    that can still speak for the fixture. Four refusals, each of which is the
    conservative direction:

    * **no surviving counterpart** ⇒ keep. An orphan is the whole point of
      #7260; voiding it deletes the game from the site.
    * **the subject carries a result** ⇒ keep. A row holding a score or a
      ``completed_at`` is never taken back, whatever else is true of it. This
      is the test that makes the arm unable to destroy a result *by
      construction* rather than by the caller's care.
    * **the subject carries an authority id** ⇒ keep. An anchored row is
      #2693's to reconcile under the anchor channel (#1946), and D39 puts that
      population in another lane. This arm only ever disposes of rows with
      nothing behind them.
    * **no survivor starts within :data:`TERMINAL_TAKEBACK_SAME_START_TOLERANCE`**
      ⇒ keep. CERT-3213's finding: the screen's ±30h window is sized for a
      REFUSAL and cannot be spent as the identity for a destructive write. 640
      measured pairs of provably-distinct real games sit inside it — MLB
      doubleheaders from 6h, back-to-backs around 23h — and without this test
      the arm deletes the second game of a doubleheader because the first one
      finished with a score. The screen still decides which rows are
      CANDIDATES; this decides which of them is the same GAME.
    * **no survivor carries evidence** ⇒ keep. Two resultless, unanchored rows
      past their kickoff are a pair this arm cannot rank, and "we cannot tell"
      must never be spent as "go ahead". #7617 owns that shape.

    So the rule is strictly narrower than the one the shipped one-shot repair
    ran on (a survivor exists, full stop) — it can only ever refuse rows that
    repair would have taken, never reach a row it would not.

    🔴 AND THE ASYMMETRY IS DELIBERATE. At revival time a false positive from
    the screen costs a row that stays invisible; here it costs a card that
    DISAPPEARS. That is the more expensive direction, which is why the screen's
    verdict alone is not enough to license a write and the evidence tests are
    stacked on top of it. Every one of them fails closed.

    ``retired_by_the_arm`` is the same fence the sibling predicate carries and
    for the same reason: 2,544 rows are ``voided`` for unrelated reasons and
    match the retirement predicate, so scope is membership of the arm's own
    backup table, established by the caller's JOIN rather than re-derived here.

    Keyword-only with no defaults: every input is a question the caller must
    have actually asked. A caller that is out of date fails to construct the
    call rather than silently getting a permissive answer.
    """
    if not retired_by_the_arm:
        return False
    if not has_surviving_counterpart:
        return False
    if subject_carries_result:
        return False
    if subject_carries_authority_id:
        return False
    if not a_survivor_proves_the_same_fixture:
        return False
    return bool(a_survivor_carries_evidence)


def is_retired_event_status(status) -> bool:
    """Has this row been taken off the schedule without being deleted?

    The single question every user-facing BY-ID read of an event asks before it
    serves the row. ``None`` and any unrecognised word are False: a row whose
    state we do not recognise is a row we have no standing to hide.
    """
    return status in RETIRED_STATUSES


def authority_may_settle(status, *, allow_unstarted: bool = False) -> bool:
    """May a terminal verdict be written onto a row in this state? (live/048)

    True for ``live`` and ``suspended``; False for a row already settled
    (churning ``closed`` into ``completed`` rewrites history for no reader) and
    for ``scheduled`` (a match nobody has started cannot have finished).

    ── ``allow_unstarted``: THE REASON ABOVE EXPIRES, THE REFUSAL DOES NOT (#5501) ──

    "A match nobody has started cannot have finished" reads ``scheduled`` as an
    OBSERVATION — we watched, and it had not begun. For most rows it is one.
    It is not one here. ``Event.status`` is ``mapped_column(default="scheduled")``,
    so ``scheduled`` is also what a row is born holding when nobody has looked at
    it yet, and the two are indistinguishable in the column.

    MEASURED on production 2026-09-23: 820 rows sat ``scheduled`` with a
    ``commence_time`` more than seven days past, and **448 of them were created
    AFTER their own kickoff** — 328 MLB rows minted in a single pass on
    2026-08-20 for games played between April and August. For those the word was
    never an observation about the match; it was the column default. Every
    settle path is bounded to 48h past kickoff, so none of them can be reached
    again: too anchored to be retired, too old to be settled, and — unlike the
    ``live``/``suspended`` stragglers of #6280 — invisible even to the deep arm
    built for exactly that gap, because its status filter names the two states
    this population is not in.

    So the flag is opt-in and stays narrow. It is for a caller that has already
    established, on its own evidence, that the row is late rather than unplayed:
    matched to the authority BY ``espn_id`` (never by name), on a board day more
    than 48 hours past, with ESPN reporting ``post``/``completed``. The refusal
    is unchanged for every other caller, and ``scheduled`` deliberately does NOT
    join :data:`SETTLEABLE_STATUSES` — moving it there would hand the same
    permission to the live pass, where "nobody has started it" really is an
    observation and the guard is still doing work.
    """
    if status in SETTLEABLE_STATUSES:
        return True
    return allow_unstarted and status in UNSTARTED_SETTLEABLE_STATUSES


def play_resumes(status) -> bool:
    """Does a report of play in progress put this row back on court? (live/048)

    The door out of :data:`EVENT_SUSPENDED` in the direction of ``live``. Its
    twin in the terminal direction is :func:`authority_may_settle`; between
    them, a suspended row is reachable from both of the states it can legally
    become, which is what stops the new state being a trap.

    ⚠️ THAT LAST SENTENCE WAS TRUE OF THE PREDICATES AND FALSE OF THE ROWS
    (#5532/#5130). A predicate returning True says a door is *permitted*, not
    that anything will ever walk through it. Every writer on the other side of
    both doors is keyed on a provider id AND bounded to 48h past kick-off, so a
    row with no id — measured 2026-09-12: **10,704 of them, arriving at ~600 a
    day, the oldest two years old** — satisfies both predicates forever and is
    reached by neither. It read "paused" to every surface that buckets it.
    :func:`suspended_row_is_unreachable` is the missing test and the arm in
    ``espn_sync._transition_event_statuses_impl`` is the door that was never
    there. The claim above holds only with its precondition stated: *reachable*
    means something upstream can still select the row.

    Deliberately NOT true for ``completed``/``closed``: un-settling a row that
    something with standing settled is a bigger claim and keeps its own
    predicate, ``espn_helpers.espn_replay_unsettles`` (#1201), which clears
    ``completed_at`` in the same write.
    """
    return status in RESUMABLE_STATUSES


# ── RUNG 2: VENUE SETTLEMENT (#2591 / #7878, live/494) ───────────────────────
#
# ``EVENT-GRAPH-DOCTRINE`` §R declared this rung on 2026-09-02 and closed with
# the sentence that is the whole reason this block exists:
#
#     "Rung 2 (venue settlement) is DECLARED here and not yet wired into either
#      net."
#
# Nineteen days later it still was not, and the hole it leaves is the one a
# reader sees. Rung 1 (the authority's status feed) does not cover ATP/WTA
# challengers, Serie C, Ettan or CS2 — doctrine rule 8 names those as
# venue-authority-of-last-resort — so nothing above rung 4 ever speaks about
# them, and the only thing that can take the row off the live board is a wall
# clock, which §R puts BELOW the lowest rung. Until that clock runs out — 3.0h
# past the stored kickoff plus the arm's own 0.5h margin for a never-observed
# tennis row, 6.0h for one something has reported on — the row keeps its LIVE
# badge and, via ``_extend_win_prob_history_to_live_edge`` (#920), keeps growing
# a synthesised flat line from the last real capture to *now*: the longer the
# match has been over, the more confident the chart looks about it. And the
# clock is measured from a kickoff these rows do not really have, so on the ones
# whose stored start lands after the match it never runs out on time at all.
#
# MEASURED ON PRODUCTION 2026-09-21 22:0xZ, the slate that named it: **30**
# ``status='live'`` events carried a ``resolved`` linked market; **25** carried
# one this predicate accepts. Their venue settlements land 10 minutes to 3h18m
# before the read — `15316478 Goffin vs Lajal` settled 17:50Z and was still
# badged LIVE at 22:00Z, `15314994 Reveal vs. Pandaric` settled 17:19Z. Nine are
# tennis, ten esports, six lower-league soccer. Not one carries an ``espn_id``.

#: Our classifier's word for "this market decides who wins the contest".
#: Spelled here rather than imported so the two modules cannot drift on the
#: string; :func:`venue_settlement_ends_the_match` asserts the equality.
FULL_CONTEST_WINNER_CLASS = "moneyline"

#: A settled three-way contest answers with neither competitor. Same two tokens
#: as ``market_shape._DRAW_TOKENS``; spelled here for the reason
#: :data:`FULL_CONTEST_WINNER_CLASS` is, and asserted equal to that set by the
#: suite so the two cannot drift into disagreeing about what a drawn match is.
DRAWN_CONTEST_OUTCOMES = frozenset({"draw", "tie"})


def winning_outcome_names_a_competitor(outcome_name, home_team_name, away_team_name) -> bool:
    """Does the settled leg answer with a PARTICIPANT, or a drawn contest?

    🔴 THIS FUNCTION EXISTS BECAUSE THE SHIP WITHOUT IT SUSPENDED A LIVE MLB GAME,
    and it was the author who found it, on production, before merge — CERT-3264's
    own correction block records the miss in full.

    :func:`classify_game_market_class` reads the market's NAME. That is enough to
    refuse every derivative that announces itself there — ``… : Map 1`` lands
    ``other``, ``… : Total Maps`` lands ``total``, ``… - Halftime Result`` lands
    ``other``. It is not enough for a derivative published under a name
    **identical to the bare matchup**, because then there is nothing in the name
    to read. Measured on production 2026-09-22 00:1xZ: Kalshi market ``1028088``
    is named exactly ``Washington Nationals vs. Detroit Tigers`` and settles
    **NRFI** — no-run-first-inning. It classifies ``moneyline``, it is
    ``resolved``, its winning leg is ``api_settlement``, and on the read it would
    have ended event ``15316384`` — a Tigers/Nationals game then in the **Top of
    the 7th at 9-0**, ESPN-anchored and still being scored. The venue publishes
    the same question a second time, correctly named
    (``Will there be a run scored in the first inning?: …``), and THAT one is
    refused by the classifier. Only the bare-named twin gets through.

    So the tell is not in the name; it is in the ANSWER. A market that decides
    who wins a contest answers with one of the two competitors, or says the
    contest was drawn. ``NRFI`` is neither, and neither is ``Over``, ``Yes``, a
    scoreline or a player.

    WHY NOT :func:`~app.utils.team_side.resolve_team_side`, which asks almost
    exactly this. Because its containment is a PREFIX test, and it was replayed
    over this arm's own served population before being rejected rather than
    reasoned about: it refuses the MLB defect and **also refuses four of the
    tennis rows this ship exists for** — the venue answers with a full name
    (``Juan Cruz Martin Manzano``) where we store a surname (``Martin Manzano``),
    which is a suffix, not a prefix. Widening that module was the other option
    and is rejected too: its own docstring says its two readers
    (``period_window_grade``, ``final_score_margin``) want the strict test
    because both print a verdict under a club's name, so loosening it to rescue
    this arm would move what those readers show. One arm's problem does not get
    solved in a helper two other readers depend on.

    The test here is WHOLE-TOKEN containment in either direction, normalised by
    :func:`~app.utils.team_side.normalize_team_text` (shared, because it is a
    pure normaliser and carries no policy):

    * ``{martin, manzano} ⊆ {juan, cruz, martin, manzano}`` — the venue's fuller
      name names our competitor. Accept.
    * ``{detroit} ⊆ {detroit, tigers}`` — a short name for a long one. Accept.
    * ``{nrfi}`` meets neither side in either direction. Refuse.

    **Exactly one side may match**, which is :func:`resolve_team_side`'s
    fail-safe kept rather than reinvented: ``"New York"`` on a Yankees/Mets
    matchup names both sides and therefore names neither, and a row we cannot
    orient is a row we do not end. Replayed over the 2026-09-22 00:3xZ slate this
    keeps 8 of 9 genuine settlements (all four tennis, both esports, the soccer
    winner and its draw) and loses exactly the NRFI row.

    Failing CLOSED is the whole design. A settlement we decline costs the reader
    nothing he is not already paying — the staleness arm reaches the row an hour
    or two later, which is today's behaviour — while a settlement we accept
    wrongly takes a game off the live board while it is being played.
    """
    from app.utils.team_side import normalize_team_text

    answer = set(normalize_team_text(outcome_name).split())
    if not answer:
        return False
    if answer <= DRAWN_CONTEST_OUTCOMES:
        return True

    sides_named = 0
    for side_name in (home_team_name, away_team_name):
        side = set(normalize_team_text(side_name).split())
        if side and (side <= answer or answer <= side):
            sides_named += 1
    return sides_named == 1


def venue_settlement_ends_the_match(
    market_class, market_status, winner_resolution_source, outcome_names_a_competitor
) -> bool:
    """Has the venue PAID OUT on who wins this contest? (rung 2 of §R)

    Four facts, and each one is load-bearing against a different way of being
    wrong. Pure, so the net that spends it can be tested without a venue.

    1. **The market decides the CONTEST, not a piece of it.** ``market_class``
       comes from :func:`~app.utils.game_market_class.classify_game_market_class`
       and must be exactly ``moneyline``.

       🔴 THIS IS THE CONJUNCT THAT EARNS THE FUNCTION, and the production slate
       proves it rather than the docstring asserting it. A tennis match carries
       one settleable question, so "any resolved market" and "the winner market"
       look like the same rule on the rows that motivated this. They are not the
       same rule on the rows next to them: on 2026-09-21 `15315003` (Huskies
       eSport vs. BIG Academy) settled ``Map 1`` at 19:14:45Z, ``Map 2`` at
       20:06Z, ``Total Maps`` at 20:44Z and the match itself at **20:49:37Z**.
       "Any resolved market" ends that match **1h35m early**, mid-play, with a
       Final on screen while Map 2 is being played. `15315004` is 1h49m,
       `15314994` 36m. Same class as #5432/#5311 — a derivative published as the
       match result — and the same class ``content_understanding``'s
       ``child_moneyline`` disagreement was written to catch at ingest.

       The classifier's ordering does the work: team props, totals, spreads and
       ticker-only tells are all taken BEFORE the bare-matchup winner catch, so
       ``… : Map 1`` lands ``other`` and ``… : Total Maps`` lands ``total``.

       ⚠️ AND IT ONLY REACHES DERIVATIVES THAT ANNOUNCE THEMSELVES IN THE NAME.
       The paragraph above was written as though this conjunct were sufficient,
       and it is not: a derivative published under a name IDENTICAL to the bare
       matchup leaves the classifier nothing to read, and one of those ended a
       live MLB game in review. That hole is conjunct 4's, not this one's.

    2. **The venue closed the market.** ``resolved`` only. An ``open`` market
       priced at 0.99 is a price, and §R rung 4 says a price may conclude
       nothing — it is the same quote a venue will keep showing through a rain
       delay and long after the players have left.

    3. **Something with tier-3 authority wrote the winner.**
       ``winner_resolution_source`` is the ``resolution_source`` of a leg
       carrying ``is_winner IS TRUE``, and it must be
       :func:`~app.utils.resolution_authority.is_authoritative` — the venue's own
       settled result (``api_settlement``, the ``clob_*`` family,
       ``datagolf_settlement``, ``settlement_sync``). All 33 graded legs on the
       measured slate were ``api_settlement`` from ``kalshi``.

       Tier 3 is the ONLY tier admitted here, and ruling 038 is why rather than
       tidiness: no tier-3 member reads our own ``events`` columns, so this
       predicate cannot end a match on a verdict we computed from the very row
       we are about to overwrite. A tier-2 ``game_score`` grade is derived from
       ``home_score``/``away_score``; admitting it would let a frozen mid-game
       score settle the match it was frozen from, which is the CAL-P002 loop
       live/048 removed from the net below.

    4. **The settled leg answers with a PARTICIPANT.**
       ``outcome_names_a_competitor`` is
       :func:`winning_outcome_names_a_competitor` applied to the winning leg's
       name and the event's two sides. It is passed in rather than computed here
       so this function stays pure over scalars like its three siblings.

       This is the conjunct conjunct 1 cannot cover, and it is here because the
       ship without it suspended a live MLB game: Kalshi market ``1028088`` is
       named exactly ``Washington Nationals vs. Detroit Tigers`` — so conjunct 1
       reads ``moneyline`` — and settles **NRFI**. Conjuncts 2 and 3 pass it too:
       the venue really did close it and really did grade it ``api_settlement``.
       Every existing guard says yes, and the match was in the Top of the 7th.
       A market that decides a contest answers with a competitor or with a draw;
       ``NRFI`` is an answer to a different question wearing the match's name.

    A ``None`` source (ungraded), a guess-family source and an unrecognised one
    all answer False — :func:`~app.utils.resolution_authority.authority_tier`
    fails safe to -1 for the unknown, so a source added without being classified
    cannot end a match by being new.
    """
    from app.utils.resolution_authority import is_authoritative

    if market_class != FULL_CONTEST_WINNER_CLASS:
        return False
    if market_status != "resolved":
        return False
    if not outcome_names_a_competitor:
        return False
    return is_authoritative(winner_resolution_source)


# ── Which board day is the authority answering about? (#4652) ────────────────
#
#: ESPN files a fixture under the board day of its **Eastern** local start, and
#: a bare ``/scoreboard`` call returns the board for the Eastern day it is asked
#: on. Those two facts are the same fact for almost every game and come apart
#: for exactly one population: a match that is still being played when Eastern
#: midnight passes.
ESPN_BOARD_TIMEZONE = ZoneInfo("America/New_York")


def espn_board_date(moment) -> str:
    """Which ESPN board day is this instant filed under? ``"YYYYMMDD"``."""
    return moment.astimezone(ESPN_BOARD_TIMEZONE).strftime("%Y%m%d")


#: A start before this Eastern hour may be on the board of the day BEFORE (#1132).
ESPN_LATE_NIGHT_ENDS_HOUR = 6


def espn_board_days(commence_time) -> tuple[str, ...]:
    """Every board day a game with this start may be filed under, likeliest first.

    One day for almost every game. Two for a start from midnight to 5:59 AM Eastern,
    because a 7 PM tip-off in Honolulu is midnight in New York and ESPN keeps it with
    the evening's games (#1132): both Hawai'i home games of Dec 12 and Dec 22 2026 were
    read until 05:10Z, when the undated board rolled over, and never again. Their own
    Eastern day's board, the only one asked for, did not hold them.

    The own day stays in the answer: a morning match in Asia may be filed there. Rows
    are looked up by ``espn_id``, so a board without the game changes nothing.
    """
    local = commence_time.astimezone(ESPN_BOARD_TIMEZONE)
    own_day = local.strftime("%Y%m%d")
    if local.hour >= ESPN_LATE_NIGHT_ENDS_HOUR:
        return (own_day,)
    return ((local.date() - timedelta(days=1)).strftime("%Y%m%d"), own_day)


def authority_board_day_has_rolled(commence_time, now) -> bool:
    """Has ESPN's undated board moved on from the day this match is filed under?

    🔴 **THE AUTHORITY WAS NEVER ASKED — #4652.**

    ``update_event_fields_from_espn`` settles a row the moment ESPN says
    ``post``/``completed``, and :func:`authority_may_settle` deliberately admits
    ``suspended`` as well as ``live`` so a match that went quiet can still be
    ended by an authority that speaks up later. Both are correct. Neither ever
    ran on the population below, because ``_sync_espn_live_events`` fetched the
    board with **no date** — so the only day it could ever ask about was today's.

    MEASURED, production 2026-09-10 08:20Z. Four MLS fixtures kicked off at
    ``02:30Z`` (10:30 pm ET on the 9th) and finished around ``04:30Z``. Eastern
    midnight is ``04:00Z``, so by full time the undated board had already rolled
    to the 10th and listed twelve ``pre`` fixtures — none of them the games that
    had just ended. ESPN knew perfectly well: ``?dates=20260909`` returned all
    fourteen of that day's matches, every one ``state=post completed=True FT``.
    We simply asked the wrong day, every pass, forever.

    The rows do not recover. Nothing else settles them, so the wall-clock net
    turned them ``suspended`` and there they stayed — up to **151 hours** at the
    time of measurement. Two of them sat at the top of ``/sports/soccer_usa_mls``
    under "Live & Paused 2" reading *"No result reported"* while the thirteen
    games that finished alongside them were correctly Finished with scores, and
    one printed *"last score 1-0"* for a match ESPN records as 2-0 — a frozen
    mid-game score presented as the closest thing the page had to a result.

    ── WHY THIS IS A DATE QUESTION AND NOT A STATUS ONE ──

    The tempting reading is that ``suspended`` is missing from the candidate
    queries — and it is, in both of them. But widening those alone is INERT:
    the board they are matched against still does not contain the match, so the
    rows are fetched, unmatched, and left exactly as they were. The status
    partition is a second lock on the same door; this is the first one.

    Asking the wrong day is safe by construction — the straggler pass matches on
    ``espn_id`` only, so a board that does not contain the row is a no-op rather
    than a mismatch.

    #1132: a game that starts just after Eastern midnight is on the board of the day
    before, so for it the undated board has rolled as soon as that evening's has.
    """
    today = espn_board_date(now)
    return any(day != today for day in espn_board_days(commence_time))


# A source captured something this recently ⇒ the game is still being played, so
# a wall-clock timeout is NOT evidence that it is over. Deliberately the same 30
# minutes the espn_sync docstring has always claimed.
STILL_ACTIVE_MINUTES = 30

# ── A VENUE PRICE IS NOT EVIDENCE OF PLAY (rung 4: never) ────────────────────
#
#: Sources that quote a PRICE on a match rather than report ON it — the bottom
#: rung of the ladder above, named so the SQL can exclude it.
#:
#: This is the SAME argument :func:`commence_time_is_a_reported_start` already
#: makes one field over — *"Kalshi prices tomorrow's match all night, so every
#: row would qualify and the guard would be a no-op that reads as a safeguard"*
#: — and q076 applied it only to the START side. The HOLD side kept counting
#: venue ticks, so the two halves of the same rule disagreed.
#:
#: MEASURED, production 2026-09-02. Six US Open matches (De Jong/Passaro,
#: Bergs/Taberner, Kasatkina/Badosa, Molcan/Bonzi, Jović/Frech, Linette/Jones)
#: read ``status='live'`` while carrying a ``completed_at``. Every one of their
#: post-commence ``win_prob_snapshots`` rows — 1,037 of them across the seven
#: candidates — was ``source='kalshi'``. Not "mostly": there was no ESPN, MLB,
#: stat-model or StatPal snapshot on any of them. The hold guard was being
#: satisfied 100% by price ticks, and ``derive_completed_at`` then stamped a
#: game-end time off one. ESPN, the authority, had all six SCHEDULED to resume
#: that afternoon — none had finished at all.
#:
#: A DENYLIST, not an allowlist, and deliberately: StatPal writes
#: ``source='statpal'`` and is not in ``WIN_PROB_SOURCES`` at all, so an
#: allowlist would silently drop a real play source. The completeness risk runs
#: the other way — a NEW venue that nobody classifies — and that is what
#: ``test_every_market_source_is_named_a_venue`` pins against the registry's own
#: ``source_type == "market"``.
VENUE_PRICE_SOURCES = frozenset({"betting", "kalshi", "polymarket"})

_VENUE_SOURCE_SQL_LIST = ", ".join(f"'{s}'" for s in sorted(VENUE_PRICE_SOURCES))

# One batched query for a whole candidate set: the most recent snapshot from a
# source that REPORTS ON the game, landing at or after the event's own
# commence_time. Pre-commence rows are excluded because a pregame line says
# nothing about when play ended; venue prices are excluded because a price says
# nothing about play at all.
#
# ``odds_snapshots`` is gone from the union entirely rather than filtered: every
# row in that table is a bookmaker line, which is the "betting" venue by
# definition. There is no play-reporting arm of it left to keep.
#
# ═══ #7617: `captured_at` IS WHEN THE VALUE STARTED, NOT WHEN WE LAST HEARD ═══
#
# The freshness read is ``GREATEST(captured_at, valid_until)``, and the two
# columns are not two guesses at one fact — they are the two ends of one
# observation. ``tasks/snapshots.py`` writes a NEW row only when the value
# MOVES; a source that reports the same probability again gets
# ``reading_count += 1`` and ``valid_until = now`` on the row it already has.
# So ``captured_at`` answers "when did this reading begin", and only
# ``valid_until`` answers the question this query is actually asking: when did
# a source that reports on play last say anything at all.
#
# MEASURED, production 2026-09-20 (#7617, the specimen lane1/537 photographed).
# Event 14782150, CLE @ TB, a weather delay in the FOURTH QUARTER with 2:00 on
# the clock and Cleveland up four. Its ESPN ``win_prob_snapshots`` row:
#
#     captured_at 20:02:39Z · valid_until 22:00:49Z · reading_count 109
#
# ESPN reported on that game **109 times** across the delay and the old
# ``MAX(captured_at)`` read it as one observation, 118 minutes stale. The
# corroborating channel says the same thing from outside this table: 253
# ``espn_snapshots`` rows, unbroken at ~9 per ten minutes, ``period='Delayed'``,
# right up to 22:17:39Z. The authority never went quiet for a single minute.
#
# The arithmetic, because it is what makes the reading decisive rather than
# merely wrong. Kickoff 17:00Z; ``americanfootball`` maximum 4.5h plus the arm's
# own 0.5h margin ⇒ the net becomes entitled to fire at 22:00Z. The old reading
# had been stale since 20:32:39Z (``captured_at`` + ``STILL_ACTIVE_MINUTES``),
# so it fired on the first pass that was allowed to. The new reading at that
# minute is 22:00:49Z — twelve seconds old — and holds. Both staleness nets,
# ``espn_sync._transition_event_statuses_impl`` and
# ``odds_polling.detect_and_close_stale_events``, consult this one query, so
# both were handed the same false silence. lane1/537 photographed the result at
# ~22:10Z: a marquee NFL game under the league page's "NO RESULT REPORTED"
# heading while it was being played, until the authority posted its final at
# 22:18:51Z and settled the row.
#
# A DELAY IS THE WORST PLACE TO READ A FROZEN VALUE AS SILENCE, and not by
# accident: a stopped game is exactly the state in which the win probability
# CANNOT move, so the dedup that makes this column efficient is guaranteed to
# fire for the whole of it. The rarer and more dramatic the pause, the more
# certain the misreading.
#
# WHY THIS DOES NOT RE-OPEN live/042 (a venue tick holding a finished match
# live forever). It would, if the venue exclusion above were not there — the
# same specimen's Kalshi row was still having its ``valid_until`` bumped at
# 01:00Z, two and a half hours after the final whistle, because a market stays
# open long after play ends. Reading ``valid_until`` makes that exclusion
# strictly MORE load-bearing than it was, which is why the Postgres contract
# test asserts the venue case directly rather than trusting the filter to stay.
#
# MEASURED BLAST RADIUS, same night, every ESPN-anchored event of the previous
# 24 hours (44 completed + 6 live): **one** row's reading moves by more than
# ``STILL_ACTIVE_MINUTES`` — the specimen, by 118.2 minutes. The mean move is
# 2.9 minutes and the live rows' is 0.5. This is a change that is inert on the
# ordinary game and decisive on the delayed one.
#
# ``COALESCE`` because ``valid_until`` is nullable and is NULL on a reading
# nothing has yet superseded or re-observed; ``GREATEST`` rather than a bare
# ``valid_until`` so a row can never read OLDER than its own start.
# ``captured_at >= e.commence_time`` is deliberately left keyed on the START of
# the reading: a value first seen before kickoff is a pregame line however long
# it is re-observed afterwards, which is the same argument the paragraph above
# makes about venue prices.
#
# ═══ #10090: THE VENUE EXCLUSION IS AN INDEX CONDITION, NOT A FILTER ═══
#
# MEASURED, production 2026-10-29 (pg_stat_statements, latency's lock-holder
# read): 1,643,779 calls, mean 277 ms, max 247 s — the largest single cost in
# the status pass. Production's only per-event index is ``ix_winprob_event_source
# (event_id, source)``, and ``source NOT IN (…)`` cannot be an index condition, so
# the old single-arm form fetched EVERY row of every candidate event from the
# heap and threw the venue rows away afterwards. Venue rows are 93% of the table
# (polymarket 50%, kalshi 43%); that night's 54 live events held 34,231 rows of
# which 235 were play sources.
#
# So the rows are reached through the ranges BETWEEN the venue names instead:
# ``source IS NULL``, ``< 'betting'``, ``> 'betting' AND < 'kalshi'``, …,
# ``> 'polymarket'``. Each arm is an index range on (event_id, source), the arms
# are disjoint, and together they are exactly "NULL or not a venue" under any
# deterministic collation, provided the names are in the column collation's
# order (Python's ``sorted`` agrees for lowercase ASCII; production's planner
# proves it by eliding the redundant filter on every arm). The original
# denylist stays in the outer WHERE as the definition: if an arm ever covered a
# venue name, it would still be filtered out. The answer is unchanged:
# same rows, same per-row expression, same MAX. Plan-only, same night: cost
# 55,844 → 4,552 (54 live events) and 437,317 → 48,518 (615 suspended); one
# event, EXPLAIN ANALYZE, 124 ms / 3,178 buffers → 7.8 ms / 533.
_VENUE_NAMES_SORTED = sorted(VENUE_PRICE_SOURCES)
_NON_VENUE_SOURCE_RANGES = (
    ["source IS NULL", f"source < '{_VENUE_NAMES_SORTED[0]}'"]
    + [
        f"source > '{lo}' AND source < '{hi}'"
        for lo, hi in zip(_VENUE_NAMES_SORTED, _VENUE_NAMES_SORTED[1:])
    ]
    + [f"source > '{_VENUE_NAMES_SORTED[-1]}'"]
)
_NON_VENUE_SNAPSHOT_ARMS = "\n                UNION ALL\n".join(
    f"""                SELECT event_id, source, captured_at, valid_until
                  FROM win_prob_snapshots
                 WHERE event_id = ANY(:event_ids) AND {arm}"""
    for arm in _NON_VENUE_SOURCE_RANGES
)
LAST_POST_COMMENCE_SNAPSHOT_SQL = f"""
    SELECT x.event_id, MAX(x.last_seen) AS last_snap
    FROM (
        SELECT w.event_id,
               GREATEST(w.captured_at, COALESCE(w.valid_until, w.captured_at))
                   AS last_seen
          FROM (
{_NON_VENUE_SNAPSHOT_ARMS}
               ) w
          JOIN events e ON e.id = w.event_id
         WHERE w.captured_at >= e.commence_time
           AND (w.source IS NULL OR w.source NOT IN ({_VENUE_SOURCE_SQL_LIST}))
    ) x
    GROUP BY x.event_id
"""


# The candidate rows for :func:`venue_settlement_ends_the_match`, one per
# (market, graded leg). The predicate is applied in Python because the
# contest/derivative distinction is `classify_game_market_class`'s and that is a
# recognizer, not a column — encoding a second copy of it in SQL is how the two
# would come to disagree about `… : Map 1`.
#
# ``e.commence_time <= :now`` is NOT cosmetic and NOT the wall-clock gate this
# rung is defined against. It fences off the ``FUTURE_SETTLED_STATUSES`` repair
# three arms further down `_transition_event_statuses_impl`, which resets a
# scoreless row in ANY of ``completed``/``closed``/``suspended`` — ``suspended``
# was added to that set by #4114, so this arm's own write is in it — when the
# row's kickoff is more than an hour in the FUTURE (#190). On this population
# that is a live hazard rather than a hypothetical: these rows carry
# `close_time`-as-`commence_time` provenance (gotcha #14), so their stored
# kickoff routinely lands AFTER the venue's own settlement — `15315005` read
# `commence_time 22:00Z` on 2026-09-21 against a market the venue settled at
# 18:39Z. Without this line the two arms would trade such a row between
# ``suspended`` and ``scheduled`` every sixty seconds.
VENUE_SETTLED_GAME_MARKETS_SQL = """
    SELECT e.id            AS event_id,
           e.home_team_name AS home_team_name,
           e.away_team_name AS away_team_name,
           s.key           AS sport_key,
           fm.name         AS market_name,
           fm.external_id  AS market_external_id,
           fm.status       AS market_status,
           fo.name         AS winner_outcome_name,
           fo.resolution_source AS winner_source
      FROM events e
      JOIN futures_markets fm ON fm.event_id = e.id
      JOIN futures_outcomes fo ON fo.market_id = fm.id AND fo.is_winner IS TRUE
      LEFT JOIN sports s ON s.id = e.sport_id
     WHERE e.status = 'live'
       AND e.commence_time <= :now
       AND fm.status = 'resolved'
"""


# The write, as a compare-and-set rather than an ORM attribute assignment.
# ``status = 'live'`` is repeated in the WHERE deliberately: the SELECT above
# and this UPDATE are two statements, the net runs every 60 s, and the row in
# between is one the authority may settle at any moment. A CAS makes "somebody
# else got here first" a zero-rowcount no-op instead of a demotion of their
# verdict. Core, not ORM, for the reason task code always is here (gotcha #4/#5)
# — and because the subsequent staleness SELECT then cannot see these rows as
# live, which is the same answer the explicit skip in that loop gives.
#
# ── IT WRITES THE SAME WORD THE STALENESS ARM DOES, AND THAT IS ARGUED ───────
#
# :data:`EVENT_SUSPENDED`, not ``closed``, even though rung 2 is entitled to
# conclude more than silence is. The entitlement is not the question; what the
# reader is served is, and that was MEASURED before choosing (production
# 2026-09-21 22:4xZ, scoreless rows holding an ``api_settlement`` winner,
# 7-day window):
#
#     suspended  1,757   ·   live  23   ·   scheduled  18   ·   closed  0
#
# `suspended` is where this whole population already lands an hour or two later,
# by the staleness arm below, and the product renders it WELL: `suspended` is in
# scope for `venue_settlement_is_askable`, so `/events/15316478` reads
# **"Settled · Lajal wins"** off the venue's own grade. `closed` is explicitly
# OUT of that scope ("the page calls it over and prints a Final"), and **zero**
# rows in this population have ever been in it — so writing `closed` would put
# 23 rows a day into a state nothing in the class has occupied, trading a named
# winner for a bare Final on a row that carries no score to print.
#
# So the row keeps the word that describes OUR record — we hold no result of our
# own — while the venue's grade beside it says who won. Both true, and the
# reader meets the second one. Three more properties come free and all of them
# are the conservative direction: nothing is graded or calibrated off a row with
# NULL scores; `AUTHORITY_BACKFILL_STATUSES` still reaches it, so ESPN can fill
# the result in later; and `play_resumes` still admits it, so the door back
# stays open on a population whose stored kickoff we know to be unreliable.
#
# `completed_at` is deliberately absent from the SET for the same reason
# `suspended` carries none anywhere else. See the arm in
# `espn_sync._transition_event_statuses_impl`.
#
# No leading newline, unlike its neighbours: every fake session in the suite
# dispatches a write with `sql.startswith("UPDATE")`, and an indented first line
# reads to them as a SELECT they then answer positionally.
SUSPEND_ON_VENUE_SETTLEMENT_SQL = f"""UPDATE events
       SET status = '{EVENT_SUSPENDED}'
     WHERE id = ANY(:event_ids)
       AND status = 'live'
"""


def game_may_still_be_running(last_snapshot, now) -> bool:
    """Is there live evidence that this game has NOT finished?

    True ⇒ hold off. A wall-clock timeout on a game something is still reporting
    on is the frozen-score producer: closing here writes a mid-game score into a
    settled event and grades the blend off it.

    No snapshot at all is NOT evidence of activity — that is the ordinary case
    for an event whose sources went quiet. Since live/048 that no longer makes
    the row CLOSEABLE, only SUSPENDABLE: the same absence, read at its true
    strength.

    ``last_snapshot`` must come from :data:`LAST_POST_COMMENCE_SNAPSHOT_SQL`,
    which excludes :data:`VENUE_PRICE_SOURCES`. Passing a venue tick in here
    re-opens live/042: a market that stays open holds a finished match live
    forever, because the hold renews itself every two minutes.

    It is the LAST-SEEN end of the observation, not the first (#7617): a source
    repeating a frozen probability is deduped onto the row it already wrote, so
    a reading built from ``captured_at`` alone calls a game in a weather delay
    silent while its authority is still reporting on it every minute. That
    query's comment carries the specimen.
    """
    if last_snapshot is None or now is None:
        return False
    return (now - last_snapshot) < timedelta(minutes=STILL_ACTIVE_MINUTES)


# ── A FORMAT'S MAXIMUM PROTECTS A MATCH THAT IS REPORTING (#3946) ────────────
#
#: The wall-clock bound for a live row that NOTHING has ever reported on, by
#: sport prefix, with a ``"default"`` floor for every sport that has no entry
#: of its own.
#:
#: THIS IS A GLOBAL CLAMP — BUT ONLY FOR NEVER-OBSERVED ROWS (#5158). Until
#: 2026-09-12 this comment read "a narrowing for two measured sports, never a
#: global clamp", and :func:`wall_clock_bound_hours` returned the sport's full
#: maximum for any sport absent from the map. That ban was written when the map
#: held two measured sports, and it did not consider the case that turned out to
#: matter: a sport we can NEVER measure *because* nothing observes it. cricket,
#: esports and ``icehockey_other`` produced fewer than five completed rows
#: carrying a score in 21 days — the same fact that puts them in this cohort —
#: and where duration data existed it was contaminated by gotcha #22
#: (``soccer_netherlands_eredivisie`` p99 51.45h). The measured bar the rest of
#: this comment sets can never be met for exactly the sports that need it, so
#: waiting for it meant those rows stayed broken forever. Alex's orchestrator
#: ruled the default in on 2026-09-11 (live/149's question (a)).
#:
#: For a row nothing has ever observed, "how long can a match of this sport
#: last" is the wrong question — the match may not be happening at all. 2.5h is
#: a "nothing has spoken" timeout, not a duration estimate.
#:
#: The clamp can only ever NARROW (:func:`wall_clock_bound_hours` takes a
#: ``min``) and only ever applies when :func:`event_has_never_been_observed` is
#: True, so a match that anything at all is reporting on keeps its sport's full
#: maximum exactly as before.
#:
#: WHY A SECOND NUMBER. ``SPORT_MAX_DURATIONS`` answers "how long can a match of
#: this sport last", and its entries are sized by the LONGEST format the sport
#: has: tennis is 6.0 because a Grand Slam five-setter can run that far. That
#: maximum is the right bound for a match something is REPORTING on, because the
#: still-running guard cannot distinguish "long" from "over" and the extra hours
#: are what stop a five-setter being suspended mid-match. It is the wrong bound
#: for a row nothing has ever reported on, because such a row cannot be the case
#: the maximum was widened for — and paying the widening anyway is what put
#: three scoreless ATP challenger matches, badged LIVE at 99%, above the US Open
#: quarter-finals on ``/sport/tennis/atp`` for six and a half hours (#3946).
#:
#: MEASURED, production 2026-09-08.
#:  * ``tennis`` = 3.0 — best-of-three. Every Slam row sits in its own sport key
#:    (``tennis_atp_us_open``, ``tennis_wta_us_open``) AND carries an
#:    ``espn_id``, so :func:`event_has_never_been_observed` excludes all of them
#:    by construction; the rows this bound reaches are the ``tennis_atp`` /
#:    ``tennis_wta`` / ``tennis_other`` tour rails, where 0 of 815 rows in seven
#:    days ever carried a score, a period, an anchor or a play snapshot.
#:  * ``soccer`` = 2.5 — measured p99 of real duration (``completed_at -
#:    commence_time``) across 30 soccer leagues in fourteen days is 2.15h, and
#:    the longest league p99 in that set is 2.62h excluding two rows whose
#:    completion was itself derived. Soccer has no ``SPORT_MAX_DURATIONS`` entry
#:    at all today, so these rows ride the 4.0h default.
#:
#:  * ``rugbyleague`` = 2.5 — MEASURED, production 2026-09-11, and the one entry
#:    here that needed no ruling because it meets the bar above:
#:    ``rugbyleague_nrl`` n=22, p50 2.00 / p95 2.21 / p99 2.26 / max 2.27, a tight
#:    distribution with no gotcha-#22 contamination. It is numerically equal to
#:    ``default`` today and so changes nothing on its own — it is here to PIN the
#:    measured value, so that moving the policy default later cannot silently
#:    move a bound somebody actually measured.
#:  * ``default`` = 2.5 — NOT a measured duration. See the clamp note above.
#:
#: The sports deliberately held OUT of the default live in
#: :data:`UNOBSERVED_DEFAULT_EXEMPT_PREFIXES`.
UNOBSERVED_MAX_HOURS: dict[str, float] = {
    "tennis": 3.0,
    "soccer": 2.5,
    "rugbyleague": 2.5,
    "default": 2.5,
}

#: The key of :data:`UNOBSERVED_MAX_HOURS` that is a fallback rather than a sport
#: prefix. Named rather than inlined because it must be excluded from prefix
#: matching: ``"default"`` is not a sport, and a row whose sport key happened to
#: start with those letters must not match it as one.
UNOBSERVED_DEFAULT_KEY = "default"

#: Sport prefixes that keep their FULL ``SPORT_MAX_DURATIONS`` maximum even when
#: never observed — the default clamp does not reach them.
#:
#: These are the exclusions the pre-#5158 comment reasoned its way to, and they
#: are preserved deliberately rather than swept away by the new default, because
#: each was a measured decision and a blanket clamp would silently reverse all
#: three. ``test_a_sport_with_no_entry_is_untouched_even_when_unobserved`` pins
#: them.
#:
#:  * ``golf`` — an 8h round is ordinary. MEASURED 2026-09-12: **0** never-observed
#:    live golf rows, so the exemption costs nothing today.
#:  * ``americanfootball`` — a 4h college game is ordinary. MEASURED 2026-09-12:
#:    **0** never-observed live rows.
#:  * ``baseball_mlb`` — MLB's own p99 real duration is 4.22h against a 5.0
#:    maximum, and half an hour of headroom is not worth the risk.
#:
#: 🔴 ``baseball_mlb``, NOT ``baseball``. MEASURED 2026-09-12, and it is the whole
#: reason this constant is prefix-matched rather than a flat sport list: the
#: never-observed live board held **7 baseball rows and none of them were MLB** —
#: ``baseball_npb`` (5) and ``baseball_milb`` (2, the worst at 4.5h elapsed and
#: entitled to 5.5h of a lit LIVE badge). The original exclusion was reasoned
#: about MLB's duration alone, but NPB and MiLB ride the same ``baseball`` prefix
#: at the same 5.0h maximum. Exempting the whole prefix would have left the single
#: worst row in #5158's cohort unfixed while reading as if it were handled.
UNOBSERVED_DEFAULT_EXEMPT_PREFIXES: tuple[str, ...] = (
    "golf",
    "americanfootball",
    "baseball_mlb",
)


def event_has_never_been_observed(
    home_score,
    away_score,
    period,
    espn_id,
    statpal_fixture_id,
    last_snapshot,
    sport_key,
) -> bool:
    """Has ANYTHING that reports on play ever said a word about this row?

    True ⇒ the only thing that has ever spoken about this match is a venue
    price, and the only reason the row says ``live`` is that a scheduled time
    passed (``scheduled → live`` promotes on the clock alone). Rung 4 of
    ``EVENT-GRAPH-DOCTRINE`` §R, with nothing above it.

    Every conjunct is a separate way for a source to have spoken, and all five
    must be silent — a one-signal version of this test would be wrong, because
    the signals are not interchangeable. Tennis never populates ``period``;
    ``tennis_atp`` never populates ``espn_id``; a US Open match populates
    ``espn_id`` from the moment it is discovered and its score only once play
    starts. The anchors are what protect the marquee: an anchored row is one the
    authority knows about and can settle, so it keeps its sport's full maximum
    however quiet it happens to be right now.

    🔴 THAT LAST SENTENCE IS FALSE FOR A SPORT WHOSE LIVE BOARD WE DO NOT READ,
    which is why ``sport_key`` is a REQUIRED argument and not a convenience.
    Soccer's live board is fenced off from ingestion on purpose
    (``statpal_api.LIVESCORES_INGESTION_DARK_SPORTS``) while the authority
    stamper still writes soccer anchors hourly, so a soccer
    ``statpal_fixture_id`` says "we have a number for this row", NOT "something
    is watching it play". Reading it as an observation bought 68 otherwise
    silent soccer rows soccer's 4.0h default instead of the 2.5h
    :data:`UNOBSERVED_MAX_HOURS` bound written for exactly them — 1.5 extra
    hours of a LIVE badge on a match nothing is reporting on (#4075, the
    regression ``dd753773`` introduced against the bound #3946 narrowed).
    :func:`~app.utils.sport_keys.statpal_anchor_is_shadow` is the one place that
    decides; every other sport's anchor protects exactly as it did before.

    ``sport_key`` is required rather than defaulted because the safe-looking
    default (``None`` ⇒ "not a shadow sport") is precisely the old, wrong
    behaviour, and it would come back silently in any caller that forgot it.

    ``last_snapshot`` must come from :data:`LAST_POST_COMMENCE_SNAPSHOT_SQL`
    (venue prices already excluded) and NONE means "no play source has ever
    captured this row post-commence" — a strictly stronger absence than the
    staleness :func:`game_may_still_be_running` reads.
    """
    anchor_is_an_observation = (
        statpal_fixture_id is not None and not statpal_anchor_is_shadow(sport_key)
    )
    return (
        home_score is None
        and away_score is None
        and period is None
        and espn_id is None
        and not anchor_is_an_observation
        and last_snapshot is None
    )


def wall_clock_bound_hours(sport_key, sport_max_hours, never_observed: bool) -> float:
    """How many hours past ``commence_time`` may this row keep claiming to be live?

    The sport's own maximum, except for a row nothing has ever observed, which
    gets the shorter of that maximum and its :data:`UNOBSERVED_MAX_HOURS` entry
    — or, since #5158, the ``default`` entry if its sport has none of its own.
    ``min`` and not a straight substitution: the unobserved bound narrows a
    window, and a sport whose maximum is already shorter than its entry must not
    have it WIDENED by this function.

    Longest matching prefix wins, so a future ``tennis_atp_us_open`` entry would
    beat ``tennis`` rather than depending on dict insertion order the way
    ``get_max_duration_for_sport`` does. That arbitration runs across the
    exemptions too, which is what lets ``baseball_mlb`` keep its full 5.0h while
    ``baseball_npb`` and ``baseball_milb`` — same prefix, same maximum, and the
    rows actually stuck on the live board — fall to the default.

    An exemption and an entry never tie: they would have to be the same string,
    and a prefix in both places is a contradiction the table should not express.
    Ties are resolved toward the exemption, the conservative direction, because
    it is the one that cannot shorten a bound.
    """
    if not never_observed:
        return sport_max_hours
    key = sport_key or ""

    entries = [
        p
        for p in UNOBSERVED_MAX_HOURS
        if p != UNOBSERVED_DEFAULT_KEY and key.startswith(p)
    ]
    exemptions = [p for p in UNOBSERVED_DEFAULT_EXEMPT_PREFIXES if key.startswith(p)]

    longest_entry = max(entries, key=len) if entries else None
    longest_exemption = max(exemptions, key=len) if exemptions else None

    if longest_exemption is not None and (
        longest_entry is None or len(longest_exemption) >= len(longest_entry)
    ):
        return sport_max_hours

    bound = UNOBSERVED_MAX_HOURS[
        longest_entry if longest_entry is not None else UNOBSERVED_DEFAULT_KEY
    ]
    return min(sport_max_hours, bound)


def venue_live_write_is_a_resurrection(status, completed_at) -> bool:
    """Would writing ``live`` here un-settle a row on a VENUE's say-so? (live/042)

    True ⇒ refuse the status write. The score write is unaffected: a later score
    from the same feed converges a frozen mid-game number on the real one, and
    gotcha #21 keeps grading out of it either way.

    The Odds API scores feed reports ``completed: false`` for anything its books
    still quote, and the reader derives ``live`` from that plus a start in the
    past. On a row nothing has settled that is the ordinary promotion. On a row
    that ALREADY carries a completion it is a venue overruling a settlement it
    knows nothing about — and because it leaves ``completed_at`` in place, what
    it actually produces is a row that is live and finished at the same time.

    MEASURED, production 2026-09-02: five US Open matches served
    ``{"status": "live", "completed_at": "..."}`` from ``/api/events/{id}``
    simultaneously.

    ── ``suspended`` IS DELIBERATELY NOT REFUSED (live/048) ──

    A suspended row is not settled and carries no ``completed_at``, so this
    returns False for it and the scores feed may promote it straight back to
    ``live``. That is rung 3 of the ladder doing its job, and it is the reason
    suspending is not a quieter way of stranding a match: the same feed that
    reports play resuming is allowed to act on it. What the feed still may not
    do is un-settle — that stays reserved for ``espn_replay_unsettles`` (#1201),
    which clears ``completed_at`` in the same write so the row never holds both
    facts at once.
    """
    return status in SETTLED_STATUSES or completed_at is not None


def derive_completed_at(last_snapshot, commence_time, now=None):
    """Best available game-end time, or None to leave it unset.

    The last real post-commence snapshot (gotcha #22 — never a backend
    processing timestamp). Returns None rather than guessing when there is no
    such snapshot: a NULL ``completed_at`` is a visible gap the repair can fill,
    whereas a plausible-looking ``now()`` is a wrong value nothing will ever
    question.

    Never returns a time that precedes the start (gotcha #46) — that inversion
    means an earlier game's data merged onto this event, and stamping it would
    manufacture the very invariant violation the audit hunts for.
    """
    if last_snapshot is None or commence_time is None:
        return None
    if last_snapshot < commence_time:
        return None
    return last_snapshot


#: Statuses a staleness net USED to put an event into. Both are "we stopped
#: hearing about it", neither is "a source told us it finished" — which is why
#: since live/048 no net writes either and the artifact this repairs is a
#: historical population rather than a growing one. Aliased to the ladder's own
#: set so the two can never drift into disagreeing about what "settled" means.
_NET_SETTLED_STATUSES = SETTLED_STATUSES


def settlement_is_a_staleness_artifact(
    status, home_score, away_score, new_commence, completed_at
) -> bool:
    """Did a staleness net settle an event that had not been played? (q066b)

    Three facts have to hold at once, and the conjunction is what makes it safe:

    1. **The row is settled** — ``closed`` or ``completed``.
    2. **It carries no score.** This is the load-bearing one. Every net in this
       codebase settles on ELAPSED WALL-CLOCK, never on a result, so a settled
       row with no score is a row nothing ever reported a finish for. A scored
       row is left alone no matter what else is true: a real result outranks any
       schedule correction, and gotcha #21 says never bulk-disturb resolution.
    3. **The owning provider has since moved the start PAST the recorded
       completion.** ``completed_at < new_commence`` is the #46 inversion, read
       here from the other side: normally it means a wrong-sibling fold and the
       correction must be refused, but on an unscored row it means the settlement
       timestamp predates the game it claims to have ended — so the settlement is
       the wrong field, not the start.

    Same class of evidence as ``espn_helpers.espn_replay_unsettles`` (ESPN
    reporting IN PROGRESS on a row we call settled), reached through a different
    door: there the live source contradicts the state, here the SCHEDULE source
    does. Both are proof the settled state is wrong, and both clear it.

    The producing shape, measured on the live US Open slate 2026-09-01: The Odds
    API published all of Aug 31's matches at one session-start default of
    15:00:00Z, the clock promoted them to ``live`` at 15:00, the staleness nets
    closed them during an ordinary poll gap, and 35 matches sat marked finished
    with no result while bookmakers were still actively pricing them — nine of
    them being played the following day.
    """
    if status not in _NET_SETTLED_STATUSES:
        return False
    if home_score is not None or away_score is not None:
        return False
    if completed_at is None or new_commence is None:
        return False
    return completed_at < new_commence

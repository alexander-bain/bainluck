"""Display helpers for live game state labels."""

from __future__ import annotations

import re


# Pre-game status_detail strings like "Wed, March 25th at 10:00 PM EDT" should
# not be stored as period values. Lives here rather than in the ESPN task
# module (#5390): it is a pure statement about period strings, this module
# imports nothing but `re`, and its old home forced every caller in
# `utils/espn_helpers.py` into a function-local import to dodge a real cycle.
#
# ESPN writes the pre-game detail in TWO shapes and the pattern only knew the
# long one. The short numeric form ("5/23 - TBD") reached production and sat in
# `events.period`. The `\d{1,2}/\d{1,2}` branch requires a digit on BOTH sides
# of the slash, which is what keeps it off the real period vocabulary —
# "Final/10", "Final/2OT" and "Final/SO" all carry a letter before the slash.
# Measured against the whole `events` table, the branch newly matches 5 rows
# and every one of them is a date.
_PREGAME_DATE_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\b"
    r"|\b\d{1,2}/\d{1,2}\b",
    re.IGNORECASE,
)


def _sanitize_period(status_detail: str | None) -> str | None:
    """Return status_detail if it looks like a game period, else None."""
    if not status_detail:
        return None
    if _PREGAME_DATE_RE.search(status_detail):
        return None
    return status_detail


_BASEBALL_HALF_ALIASES = {
    "top": "Top",
    "t": "Top",
    "bot": "Bottom",
    "bottom": "Bottom",
    "b": "Bottom",
    "mid": "Mid",
    "middle": "Mid",
    "end": "End",
}
_NON_BASEBALL_PERIODS = {"1h", "2h", "ht", "halftime", "1st half", "2nd half"}
#: The twin of `AUTHORITY_STOPPAGE_WORDS` in `frontend/lib/gameTimeLabel.ts`
#: (#8810): the words ESPN writes into `period` on a game called off.
_AUTHORITY_STOPPAGE_WORDS = {
    "postponed": "Postponed",
    "canceled": "Canceled",
    "cancelled": "Canceled",
}

#: #14184 (Call 67 inside 520: A) — source-reported resumable play stoppages
#: matching the client allowlists (`frontend/lib/gameTimeLabel.ts` and
#: `EventState.swift`). Stored DB rows on baseball can also carry compound
#: ``"<Delay>, <Inning>"`` strings (``Rain Delay, Top 5th``), which normalize
#: to the canonical prefix label.
_RESUMABLE_STOPPAGE_WORDS = {
    "suspended": "Suspended",
    "play suspended": "Play Suspended",
    "suspended - weather": "Suspended - Weather",
    "suspended - rain": "Suspended - Rain",
    "suspended - darkness": "Suspended - Darkness",
    "interrupted": "Interrupted",
    "rain delay": "Rain Delay",
    "weather delay": "Weather Delay",
    "lightning delay": "Lightning Delay",
    "delayed": "Delayed",
    "stumps": "Stumps",
}


def authority_stoppage_label(value: str | None) -> str | None:
    """ESPN's word for a game called off ("Postponed", "Canceled") when that is
    exactly what ``value`` holds, else None. Never a period of play."""
    return _AUTHORITY_STOPPAGE_WORDS.get(str(value or "").strip().lower())


def resumable_stoppage_label(value: str | None) -> str | None:
    """Canonical label for a source-reported resumable stoppage or delay (#14184)."""
    if not value:
        return None
    lowered = str(value).strip().lower()
    if not lowered:
        return None
    exact = _RESUMABLE_STOPPAGE_WORDS.get(lowered)
    if exact is not None:
        return exact
    if "," in lowered:
        prefix = lowered.split(",", 1)[0].strip()
        return _RESUMABLE_STOPPAGE_WORDS.get(prefix)
    return None


def served_stoppage_label(value: str | None) -> str | None:
    """Canonical called-off OR resumable stoppage word from a score source (#14184)."""
    return authority_stoppage_label(value) or resumable_stoppage_label(value)


def _ordinal_inning(value: str) -> str | None:
    try:
        inning = int(value)
    except (TypeError, ValueError):
        return None
    if inning <= 0:
        return None
    if 10 <= inning % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(inning % 10, "th")
    return f"{inning}{suffix}"


def _baseball_inning_label(value: str | None) -> str | None:
    if not value:
        return None

    text = str(value).strip()
    lowered = text.lower().strip()
    if lowered in _NON_BASEBALL_PERIODS:
        return None

    half_match = re.search(
        r"\b(top|t|bot|bottom|b|mid|middle|end)\b(?:\s+of)?\s+"
        r"(?:the\s+)?(\d+)(?:st|nd|rd|th)?(?:\s+inning)?\b",
        lowered,
    )
    if half_match:
        half = _BASEBALL_HALF_ALIASES[half_match.group(1)]
        inning = _ordinal_inning(half_match.group(2))
        return f"{half} {inning}" if inning else None

    inning_match = re.search(
        r"\b(?:inning\s+)?(\d+)(?:st|nd|rd|th)?(?:\s+inning)?\b",
        lowered,
    )
    if inning_match and ("inning" in lowered or lowered.isdigit()):
        return _ordinal_inning(inning_match.group(1))

    return None


#: #11220: a period that says the game is over. ESPN resets the clock to the
#: period length at the end ("Final" beside "12:00"), which is time left in
#: nothing, so a finished game serves no clock.
_FINISHED_PERIOD = re.compile(r"^\s*(final|ft|full[\s-]?time|ended|game over)\b", re.IGNORECASE)
_FINISHED_STATUSES = frozenset({"completed", "closed"})


def normalize_live_game_state(
    sport_key: str | None,
    period: str | None,
    game_clock: str | None,
    *,
    status: str | None = None,
) -> tuple[str | None, str | None]:
    """Return display-safe ``(period, game_clock)`` for API payloads.

    #11220: a finished game (``status`` completed or closed, or a period that
    says Final) serves its period and NO clock. Lakers at Hawks (15344868)
    served "Final" beside "12:00" and the iPhone titled it "Final 12:00".
    """
    status_norm = str(status or "").strip().lower()
    if status_norm == "suspended":
        return served_stoppage_label(period), None

    finished = (status_norm in _FINISHED_STATUSES) or bool(
        period and _FINISHED_PERIOD.match(str(period))
    )
    if not sport_key or not sport_key.startswith("baseball"):
        return period, (None if finished else game_clock)

    # #9208 / #14184: ESPN's stoppage word is not an inning; keep called-off
    # and resumable stoppage/delay words instead of stripping to an inning or None.
    stoppage = served_stoppage_label(period)
    if stoppage:
        return stoppage, None

    inning_label = _baseball_inning_label(period) or _baseball_inning_label(game_clock)
    return inning_label, None


# ─── #6056: WHERE A LIVE ROW IS IN ITS OWN GAME, SO TWO WRITERS CAN BE ORDERED ──
#
# `events.home_score` / `away_score` / `game_clock` / `period` have at least two
# unarbitrated writers on a live row — `espn_helpers.update_event_fields_from_espn`
# and `statpal_sync._sync_statpal_livescores` — and each one writes whatever it
# just fetched. Last write wins, so when the two feeds disagree the served state
# does not converge, it ALTERNATES. Measured on production in our own
# `score_snapshots` table for event 14637256 (Giants v Cowboys, 2026-09-14), the
# two writers are separable by their cadence offsets, `:37` and `:09`:
#
#     02:58:37  28–14   <- ESPN     03:11:37  28–20   <- ESPN
#     02:59:09  21–14   <- other    03:12:09  28–14   <- other
#     02:59:37  28–14   <- ESPN     03:12:37  28–20   <- ESPN
#     03:00:09  27–14   <- other    03:13:09  28–14   <- other
#     03:00:37  28–14   <- ESPN     03:13:39  28–20   <- ESPN
#
# A reader watching that page saw a point un-score itself, and later a
# touchdown leave the page for a minute and come back. ESPN's own snapshots over
# the same window are strictly monotonic, so neither feed is "corrupt" — the
# second one is simply BEHIND, and nothing stops a behind observation
# overwriting an ahead one.
#
# ── WHY THE PRIMARY DISCRIMINATOR IS GAME TIME AND NOT THE SCORE ──
#
# The obvious guard — "a score may not go down, ever" — is the wrong one and was
# rejected. A score going down is exactly what a legitimate correction looks
# like: a touchdown reversed on review, a point taken off after a penalty. An
# UNCONDITIONAL monotonic clamp would pin the first wrong number ever written
# and call it truth, which is a worse failure than the flicker because it never
# heals.
#
# So the discriminator is WHEN the observation was taken, in game time. An
# observation positioned strictly EARLIER in the game than the state already
# stored cannot be news, whatever it says; one positioned strictly AFTER it is
# accepted, whatever it says — including a lower score. That is the rule, and
# for every sport that carries a clock it is the whole rule.
#
# ── #6251: AT A POSITION TIE, AND ONLY THERE, THE SCORE BREAKS IT ──
#
# Game time is a discriminator only as fine as the label it is read from, and
# baseball's label has no clock in it. `live_progress_position` gives every
# observation inside one `Top 4th` the identical tuple `(inning*4 + state, 0.0)`,
# so the comparison above ties, the guard accepts, and a lagging feed overwrites
# an ahead one with nothing standing in its way. That is not a corner: MEASURED
# on production over the three days to 2026-09-15, MLB score reversions in
# `score_snapshots` split
#
#     221 pairs / 37 events   at the SAME inning-state   <- ties, accepted today
#       1 pair  /  1 event    at a different one         <- the rule above
#      70 pairs / 22 events   no period evidence either side
#
# and every one of the 221 sat on a plain `Top N` / `Bottom N` label that this
# module places perfectly well. The guard is not failing to parse them; it is
# parsing them, finding them equal, and having nothing else to say.
#
# The tie-break is the score, and the reason that is NOT the clamp rejected
# above is how narrowly it is scoped. Three fences, and the first is the one
# that matters:
#
#   * IT NEVER APPLIES TO THE AUTHORITY — see `_authority_is_correcting_itself`.
#     A feed cannot lag behind itself, so ESPN taking a point back at a tie is a
#     correction and lands at once.
#   * (#6056, 2026-09-27: this fence USED to read "only where the label names a
#     SPAN", on the premise that a lagging clocked feed lags in its clock too.
#     Football refutes it. The clock STOPS at every score, so the lagging feed's
#     clock catches up to the scoring instant while its scoreboard is still one
#     play behind: `10:43 - 3rd Quarter` against itself, 24–10 stored, 17–10
#     offered. MEASURED on the 2026-09-27 NFL slate: 26 served score reversions
#     across 10 games, 25 of them written between ESPN passes — StatPal — each
#     restoring the PREVIOUS score at a stopped clock or at `Halftime`; the 26th
#     was ESPN's own payload. So a clocked tie now takes the tie-break too, from
#     a secondary feed, and a correction from one waits for the clock to move.)
#     The two ladders must still agree on KIND — both spans or both instants — so
#     a rank COLLISION (`'Top 1st'` and `'End of 5th Period'` both place at
#     `(5.0, 0.0)`) is never read as a tie.
#   * It refuses only while the position is UNCHANGED. The instant the game
#     moves to the next inning-state the incoming position is strictly later,
#     the first rule accepts it, and the lower score lands. So a genuine
#     correction is DEFERRED by at most one half-inning, never pinned. The
#     objection to the clamp was that it never heals; this heals on the clock
#     of the game itself, exactly as the positional refusal does.
#   * It is consulted only when all four scores are readable. A missing score
#     on either side is no evidence and leaves today's behaviour untouched. A
#     tie whose score RISES, or holds, still lands.
#
# What it buys: within one half-inning a run cannot un-score itself, and at a
# stopped football clock a touchdown cannot leave the page. What it costs: a
# downward correction from a SECONDARY feed waits for the inning-state to turn
# or the clock to run. On a feed that publishes a corrected score every 30
# seconds, that is a bounded wait for a right answer against an unbounded
# flicker of wrong ones.
#
# ── IT ONLY REFUSES WHAT IT CAN PROVE, AND IT CANNOT DEADLOCK ──
#
# Unparseable on EITHER side ⇒ no refusal. A position this function cannot
# locate is not evidence of staleness, and a guard that blocks writes it does
# not understand would freeze a live game — far worse than the flicker it is
# fixing. Equal positions with no score evidence are accepted too, so a
# same-moment correction lands.
#
# There is also no way for a refusal to become permanent. The bar is the STORED
# position, which the game itself moves past: if the ahead writer falls silent,
# the behind writer catches up to the frozen bar within a minute or two and is
# accepted again. The #6251 tie-break inherits that property rather than
# weakening it — its bar is the stored position too, and it stops applying the
# moment the game leaves it. Nothing needs a timeout, and no writer is declared
# the winner — the ordering is symmetric, so whichever feed is ahead at that
# instant wins that instant.

#: `M:SS`, `MM:SS` or `MMM:SS`, with an optional tenths tail (ESPN serves
#: `0:04.2` inside the final minute of a period). Anchored: a clock is the whole
#: field or it is not a clock.
_GAME_CLOCK_RE = re.compile(r"^\s*(\d{1,3}):([0-5]\d)(?:\.\d+)?\s*$")

#: The countdown families, measured off `espn_snapshots.period` over two days of
#: production (2026-09-12/14): `'5:21 - 4th Quarter'` for football, and `Period`
#: for the hockey shape of the same string. Both count DOWN, which is what makes
#: a smaller remaining time LATER in the game.
#:
#: `Half` is deliberately absent. Soccer's clock counts UP and college
#: basketball's counts DOWN, so one `Half` label cannot be given a direction
#: from the string alone, and guessing it would invert the comparison for a
#: whole sport. Those rows fall through to "unparseable", i.e. today's
#: behaviour.
_COUNTDOWN_PERIOD_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)\s+(?:quarter|period)\b", re.IGNORECASE
)

#: `'End of 3rd Quarter'` — the same period at its last instant. Given remaining
#: `0`, which sorts it after every clocked observation in that period and before
#: the next one, with no special case anywhere else.
_END_OF_PERIOD_RE = re.compile(
    r"\bend\s+of\s+(\d{1,2})(?:st|nd|rd|th)\s+(?:quarter|period)\b", re.IGNORECASE
)

_HALFTIME_RE = re.compile(r"^half[- ]?time$", re.IGNORECASE)

#: `'OT'`, `'2OT'`, `'Overtime'` — measured on NFL rows as `'10:00 - OT'`. Ranked
#: after regulation for every sport that uses the label (4 quarters, 3 hockey
#: periods, 4 basketball quarters all end below 5).
_OVERTIME_RE = re.compile(r"\b(\d)?\s*(?:ot|overtime)\b", re.IGNORECASE)
_REGULATION_PERIODS = 4

#: TERMINAL LABELS ARE REFUSED BEFORE ANYTHING ELSE IS TRIED, and this is not
#: belt-and-braces — the measured vocabulary contains `'Final/OT'` and
#: `'Final/4OT'`, which the overtime branch below would otherwise place as a
#: LIVE overtime position (and `'Final/4OT'` as the fourth one, ranked above
#: every real moment of the game). A finished row is not a position in a running
#: game; the guard has nothing to say about one and must not pretend otherwise.
#: Caught by `test_unplaceable_labels_are_none[Final/OT]`, not by reading.
_TERMINAL_LABEL_RE = re.compile(
    r"\bfinal\b|\bft\b|\bfull[- ]time\b|\bended\b|\bpostponed\b"
    r"|\bcancell?ed\b|\babandoned\b",
    re.IGNORECASE,
)

#: Baseball has no clock, so its ordering is entirely in the label: FOUR states
#: per inning, in the order the game plays them — `Top` (visitors bat), `Middle`
#: (the break after the top half), `Bottom` (home bats), `End` (the break after
#: the bottom half, before the next inning's top).
#:
#: ── WHY `Middle`/`End` ARE RANKED NOW AND WERE NOT BEFORE (#6251) ──
#:
#: They were originally listed as deliberately unplaceable, on the stated ground
#: that they were an "unobserved family" (#5017) — the same conservatism that
#: still refuses `Half`. That premise is now refuted by measurement, and the two
#: cases are NOT alike:
#:
#: * OBSERVED. `espn_snapshots` holds `'End 8th'`, `'End 11th'`, `'End 2nd'`,
#:   `'End 3rd'`, `'Middle 7th'`, `'Middle 9th'` between 2026-03-15 and
#:   2026-08-26; and a direct read of `events.period` at 2026-09-15 00:25Z
#:   caught 2 of the 6 live MLB rows sitting on one (`'Middle 3rd'` on 15312194,
#:   `'End 7th'` on 15312187). They are the INNING-BREAK states, so they are
#:   short-lived — which is why a sparse snapshot table under-counts them and
#:   why the live table catches them a third of the time.
#: * UNAMBIGUOUS. `Half` is refused because the STRING cannot say which way its
#:   clock runs, so ranking it would invert a whole sport. Nothing is being
#:   guessed here: baseball's structure fixes top → middle → bottom → end, and
#:   the label names the state outright.
#:
#: Leaving them unplaceable is not neutral. Unplaceable means the guard stands
#: down ENTIRELY on that row — not "coarse", blind — so while a game sat in an
#: inning break, an observation from the 1st could overwrite the 9th. That
#: window is exactly when a run has just scored and the feeds most disagree.
#:
#: Ranking four states per inning rather than two also halves the tie window the
#: guard cannot see through. It does NOT close it: two observations inside one
#: `Top 4th` still tie, which is #6251's remaining half.
#:
#: ONLY the full-word spellings are ranked, on purpose. `_BASEBALL_HALF_ALIASES`
#: above canonicalises `middle` to `'Mid'`, which reads like a spelling this
#: guard should also accept — it is not, because that function is display-only
#: (`normalize_live_game_state`'s three callers are all serializers) and its
#: output is never written back to `events.period`. Checked rather than assumed:
#: `'Mid …'`, `'Bot …'`, `'T …'` and `'B …'` return 0 rows across both
#: `espn_snapshots.period` and `events.period`. Ranking an unstored spelling
#: would be the same unmeasured guess this block just finished refuting.
_INNING_STATE_RANK = {"top": 1, "middle": 2, "bottom": 3, "end": 4}
_INNING_STATES_PER_INNING = 4
#: The negative lookahead keeps this off the other sports' `End` family. Every
#: non-baseball `End` label measured across `espn_snapshots` is the
#: `'End of 3rd Quarter'` / `'End of 2nd Half'` / `'End of OT'` shape, which
#: carries an ` of ` and so cannot match `end <n><ord>` anyway; the lookahead is
#: for the unmeasured `'End 1st Period'` spelling, where stealing a hockey
#: period-end into the inning ladder would be silent and wrong. Fail-closed:
#: it can only make this branch decline, never widen it.
_INNING_STATE_RE = re.compile(
    r"\b(top|middle|bottom|end)\s+(\d{1,2})(?:st|nd|rd|th)\b"
    r"(?!\s+(?:quarter|period|half))",
    re.IGNORECASE,
)


def is_countdown_clock(value: str | None) -> bool:
    """Whether ``value`` is a game clock in the ``M:SS`` shape both writers store.

    #8322: StatPal's hockey board serves ``timer`` as the MINUTE OF THE PERIOD
    ELAPSED — a bare ``'13'``, counting UP — while ESPN's clock for the same
    game is ``'7:00'`` REMAINING, counting down. Measured side by side on
    Stars–Wild (15313798), 2026-09-24: ESPN ``19:33`` left ↔ StatPal ``1``;
    ESPN ``18:42`` left ↔ StatPal ``2``. Written into the same columns, the
    reader's badge read ``1 - 3rd Period`` and then ``19:03 - 3rd Period``
    forty-six seconds apart. A value that is not ``M:SS`` is not this kind of
    clock, whatever else it is.
    """
    return bool(value) and _GAME_CLOCK_RE.match(str(value)) is not None


def period_places_within(stored_period: str | None, label: str | None) -> bool:
    """Whether ``stored_period`` is a POSITION inside the period named ``label``.

    ``'18:42 - 3rd Period'`` and ``'End of 3rd Period'`` both place the game
    inside ``'3rd Period'``; the bare label ``'3rd Period'`` says only which
    period it is. A writer holding nothing finer than the label (#8322's
    StatPal hockey board) must not replace the finer stored value with it: the
    reader would lose the clock, and on the next ESPN pass get it back — a
    badge that blinks every minute. ``'13 - 2nd Period'`` (a bare minute
    stored before #8322) is NOT a position — it is exactly the value the label
    should replace — which is why this asks `live_progress_position` rather
    than comparing strings.
    """
    if not stored_period or not label:
        return False
    stored = str(stored_period).strip()
    wanted = str(label).strip()
    if not wanted or stored.casefold() == wanted.casefold():
        return False
    if not stored.casefold().endswith(wanted.casefold()):
        return False
    return live_progress_position(stored, None) is not None


def _clock_remaining_seconds(*candidates: str | None) -> float | None:
    """Seconds left in the period, from the first candidate that is a clock.

    Both live writers compose `period` as ``f"{clock} - {label}"`` (#5017 made
    StatPal byte-identical to ESPN on purpose), so the clock is usually readable
    off the period string itself; the separate ``game_clock`` column is the
    fallback for a writer that only fills one of them.
    """
    for candidate in candidates:
        if not candidate:
            continue
        match = _GAME_CLOCK_RE.match(str(candidate))
        if match:
            return int(match.group(1)) * 60 + int(match.group(2))
        # `'5:21 - 4th Quarter'`: take the clock off the front, if there is one.
        head = str(candidate).split(" - ", 1)[0]
        match = _GAME_CLOCK_RE.match(head)
        if match:
            return int(match.group(1)) * 60 + int(match.group(2))
    return None


def live_progress_position(
    period: str | None, game_clock: str | None
) -> tuple[float, float] | None:
    """Where this observation sits in its own game, or ``None`` if unreadable.

    Returns ``(period_rank, elapsed_key)``, comparable with ``<``: a LARGER
    tuple is LATER in the game. ``elapsed_key`` is the negated seconds remaining
    for countdown sports, so a smaller clock sorts later without the caller
    having to know which way the clock runs.

    ``None`` means "cannot locate this observation", which every caller must
    treat as "no evidence", never as "earliest". See the module note above.
    """
    if not period:
        return None
    text = str(period).strip()
    if not text:
        return None
    if _TERMINAL_LABEL_RE.search(text):
        return None

    end_of = _END_OF_PERIOD_RE.search(text)
    if end_of:
        return (float(end_of.group(1)), 0.0)

    # #6056: the break after the second period, i.e. `End of 2nd Quarter`.
    # Unplaceable before 2026-09-27, which left the guard blind for the whole
    # break — 6 of that day's 26 NFL reversions landed there. Only the whole
    # label: it is the one both writers store (ESPN's `status_detail`,
    # StatPal's `status` with an empty timer), and a sport played in halves has
    # no other placeable label for it to be ordered against.
    if _HALFTIME_RE.match(text):
        return (2.0, 0.0)

    inning_state = _INNING_STATE_RE.search(text)
    if inning_state:
        inning = int(inning_state.group(2))
        state = _INNING_STATE_RANK[inning_state.group(1).lower()]
        return (float(inning * _INNING_STATES_PER_INNING + state), 0.0)

    countdown = _COUNTDOWN_PERIOD_RE.search(text)
    if countdown:
        remaining = _clock_remaining_seconds(text, game_clock)
        if remaining is None:
            return None
        return (float(countdown.group(1)), -remaining)

    overtime = _OVERTIME_RE.search(text)
    if overtime:
        # `'OT'` is the first overtime; `'2OT'` the second.
        nth = int(overtime.group(1)) if overtime.group(1) else 1
        remaining = _clock_remaining_seconds(text, game_clock)
        if remaining is None:
            return None
        return (float(_REGULATION_PERIODS + nth), -remaining)

    return None


def _as_score(value: object) -> int | None:
    """``value`` as a score, or ``None`` if it is not one.

    Deliberately total rather than trusting the caller: three writers feed this,
    two of them from duck-typed fixture objects that make no promise about the
    type of ``home_score``. An un-coercible value is NO EVIDENCE — the same
    verdict an absent score gets — never an exception and never a zero, because
    a zero here is a real baseball score and would read as a reversion from any
    lead (gotcha: absent and empty are different claims).
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _position_names_a_span(period: str | None) -> bool:
    """Does this label name a STRETCH of game time rather than an instant?

    `'Top 8th'` locates an observation to a half-inning, minutes wide;
    `'5:21 - 4th Quarter'` and `'End of 3rd Quarter'` locate it to an instant.
    Both kinds of tie now take the #6251 tie-break (#6056, 2026-09-27 — the
    module note says why the instant exemption fell), so this no longer decides
    WHETHER a tie is broken. It decides whether two positions are on the same
    ladder at all: `'Top 1st'` and `'End of 5th Period'` both place at
    `(5.0, 0.0)`, because the inning ladder and the period ladder share a number
    line they never share a row on, and that COLLISION is not a tie.
    """
    if not period:
        return False
    return bool(_INNING_STATE_RE.search(str(period)))


def _score_would_regress(
    stored_home: object,
    stored_away: object,
    incoming_home: object,
    incoming_away: object,
) -> bool:
    """Does this observation take a run/point off a side, with all four readable?

    ``False`` unless every one of the four is a readable score: a comparison
    missing a side is no evidence, and this is only ever consulted as a
    tie-break, where "no evidence" must leave the tie accepted.

    EITHER side falling is enough. A pair where one side rises and the other
    falls is not a lagging feed and not a correction — it is two different
    games, or a feed mid-rewrite — and refusing it costs one beat.
    """
    sh = _as_score(stored_home)
    sa = _as_score(stored_away)
    ih = _as_score(incoming_home)
    ia = _as_score(incoming_away)
    if sh is None or sa is None or ih is None or ia is None:
        return False
    return ih < sh or ia < sa


def _authority_scoreboard_is_ahead_of_the_row(
    incoming_is_authority: bool,
    stored_home: object,
    stored_away: object,
    incoming_home: object,
    incoming_away: object,
) -> bool:
    """Does the AUTHORITY offer a scoreboard strictly ahead of the row's?

    #9020, production 2026-09-27, Oregon at USC (14870010). At ~02:26Z the row
    took '1:27 - 4th Quarter' — a THIRD-quarter clock (ESPN's play-by-play has
    a play at 1:27 of Q3 and none at 1:27 of Q4 by then) under a fourth-quarter
    label. The strictly-earlier rule then refused every ESPN write for the rest
    of the game, because ESPN's true clock (12:41, 8:35, 2:03 …) always sat
    "earlier" than the bogus 1:27. Worker log 02:58:44: row '1:27'/27-27, ESPN
    offered '2:03'/27-41. The served score stayed 27-27 for 34 minutes, through
    two Oregon touchdowns, on /sports and search.

    The discriminator is the scoreboard, and only from the authority. A real
    scoreboard does not run backwards, and ESPN's own feed does not lag behind
    itself (`_authority_is_correcting_itself`), so an ESPN observation that is
    ahead on one side and behind on neither cannot be an older view of the game
    the row describes: the row's POSITION is what is stale. Accepting it is how
    the row heals; refusing it pins a bad clock until the real one happens to
    pass under it.

    WHY ONLY THE AUTHORITY. From a secondary feed an earlier position with a
    higher score is the lagging feed's most convincing disguise (#6251's pinned
    case, `test_an_earlier_inning_is_still_refused_whatever_the_score_says`):
    StatPal or the odds feed can be pointed at the wrong game or mid-rewrite,
    and the row's position is the better evidence. That refusal is unchanged.

    ``False`` unless all four scores are readable, so a comparison missing a
    side changes nothing. Equal scores are not "ahead" — a tie on the board says
    nothing about which clock is right, and the strictly-earlier rule stands.
    """
    if not incoming_is_authority:
        return False
    sh = _as_score(stored_home)
    sa = _as_score(stored_away)
    ih = _as_score(incoming_home)
    ia = _as_score(incoming_away)
    if sh is None or sa is None or ih is None or ia is None:
        return False
    return ih >= sh and ia >= sa and (ih > sh or ia > sa)


def _authority_is_correcting_itself(incoming_is_authority: bool) -> bool:
    """At a span tie, is this the authority feed correcting its OWN reading?

    ── THE HOLE #6251's FIRST PASS LEFT, AND WHY IT IS THIS SHAPE ──

    The tie-break above rests on one premise: at a span tie, a LOWER score means
    a LAGGING feed is overwriting an AHEAD one. That premise is true of a
    secondary feed and false of the authority, because a feed cannot lag behind
    ITSELF. When ESPN publishes a run and then takes it back, the second reading
    is not an older observation arriving late — it is the authority's latest
    word, and it is the closest thing to ground truth we have.

    Refusing it does not protect the reader; it PINS THE ERROR. Measured on the
    specimen that failed #6251's after-check (event 15312655, Twins v Yankees,
    2026-09-16, read back out of the append-only `espn_snapshots`):

        02:00:25  Bottom 8th  home 2   <- ESPN publishes a phantom run
        02:01:25  Bottom 8th  home 2
        02:03:25  Bottom 8th  home 1   <- ESPN corrects itself, REFUSED here
        02:04:25  Bottom 8th  home 1      (still refused: same half-inning)
        02:14:25  Top 9th     home 1

    `score_snapshots` carries the 2 at `02:00:25.518390` — the same timestamp to
    the microsecond as the ESPN snapshot, i.e. the same transaction, which is
    how we know ESPN wrote the standing value it was then refused permission to
    correct. ESPN's own mistake lived three minutes. Ours lived nine, and the
    extra six were this guard's doing. That is the whole defect.

    ── WHY EXEMPTING THE AUTHORITY DOES NOT UNWIND THE FIX ──

    The fear is obvious: if the authority may always step down, does it not
    simply follow every flicker, re-opening the 19x collapse #6251 bought? It
    does not, and this is measured rather than argued. Over 2026-09-13 to
    2026-09-16, MLB rows in `espn_snapshots` (append-only, so this is a history
    of writes and not a snapshot of current values):

        262 consecutive pairs across 42 events   <- the probe is not dead
         58 of them at the SAME inning-state     <- the tie population
        152 upward steps                         <- it sees real movement
          1 downward step at a same-inning tie   <- the whole exposure
          0 of those bounced back up             <- it was a correction

    So ESPN does not flicker on MLB scores; it corrects, rarely, and when it
    corrected it was right. This exemption fires about once every three days,
    and on the only occasion it had to fire it would have been correct. The
    population #6251 actually collapsed — 221 same-inning reversions in three
    days — was never this: it was a clockless secondary feed overwriting the
    authority, and that path does not pass this flag and is untouched.

    ── SCOPE ──

    Since #6056 (2026-09-27) the caller reaches this line at ANY tie — a
    clocked instant as well as an inning — so this is also what lets ESPN take
    back a point at a stopped football clock. The same argument holds there: a
    feed cannot lag behind itself. The strictly-earlier rule is above this and
    is not exempted — an authority observation from a genuinely earlier inning is still refused,
    which is the one case where accepting it is provably wrong.

    THE SAMPLE IS THIN AND SAYING SO IS PART OF THE CLAIM. `espn_snapshots` is a
    win-probability capture table, roughly six observations per event, so 58
    same-inning pairs is what three days buys. The direction is unambiguous and
    the control pays, but this is not a 10,000-row result and must not be quoted
    as one.
    """
    return bool(incoming_is_authority)


#: #6056, 2026-10-21: how long an AUTHORITY score observation outranks a
#: secondary feed that cannot say where it is in the game. ESPN's live writer
#: re-stamps the score on every pass that confirms it (#4571), on a 60 s beat
#: whose measured p95 has run to ~112 s, so while ESPN is alive its stamp is
#: younger than this. When ESPN goes quiet the stamp ages past it and the
#: secondary feed's reading lands as it did before.
UNPLACED_SECONDARY_DEFERS_TO_AUTHORITY_SECONDS = 120.0


def _unplaced_secondary_would_regress_a_fresh_authority_score(
    incoming_is_authority: bool,
    stored_authority_score_age_seconds: float | None,
    stored_home: object,
    stored_away: object,
    incoming_home: object,
    incoming_away: object,
) -> bool:
    """With no position to compare, does a SECONDARY feed take a point off a
    score the AUTHORITY observed within the last two minutes?

    Production 2026-10-21, Spurs at Thunder (15195695), saved by ux's reader at
    390 px: ESPN wrote 31-44 at `8:08 - 2nd Quarter` (stamped 02:33:35Z); price
    cards served it at :43, :45 and :47; at 02:33:48Z StatPal wrote 30-42 and
    the card at :49 served 30-42 STILL at `8:08 - 2nd Quarter`. 30-42 was StatPal's
    own reading since 02:33:02Z: a feed that had not caught up, restoring the
    score from before ESPN's advance. The period and clock it left untouched
    say the reading carried no position this module can place, so the
    comparison below this one returned "no evidence" and the write landed.

    "No evidence" stays the answer about POSITION. This consults one other
    fact, and only from a secondary feed: the authority saw the higher score
    moments ago, and nothing in the incoming reading says it is from a later
    moment. That is the #6251 tie-break's premise (a lower score with no proof
    of being later is a lagging feed), applied where the positions cannot be
    compared instead of where they are equal.

    WHAT STILL LANDS: the authority's own corrections (it cannot lag itself);
    any secondary reading that is placeable and later; any reading that does
    not lower a side; and every reading once the authority's stamp is older
    than :data:`UNPLACED_SECONDARY_DEFERS_TO_AUTHORITY_SECONDS`, so a dark
    authority cannot freeze a real correction for longer than that.

    A negative age (the authority read the score AFTER this feed read its
    board) is fresh: the incoming reading is the older of the two. ``None``
    means the row's score was not the authority's or has no stamp, and leaves
    today's verdict alone.
    """
    if incoming_is_authority or stored_authority_score_age_seconds is None:
        return False
    if stored_authority_score_age_seconds > UNPLACED_SECONDARY_DEFERS_TO_AUTHORITY_SECONDS:
        return False
    return _score_would_regress(stored_home, stored_away, incoming_home, incoming_away)


def live_write_would_revert(
    stored_period: str | None,
    stored_clock: str | None,
    incoming_period: str | None,
    incoming_clock: str | None,
    *,
    stored_home_score: object = None,
    stored_away_score: object = None,
    incoming_home_score: object = None,
    incoming_away_score: object = None,
    incoming_is_authority: bool = False,
    stored_authority_score_age_seconds: float | None = None,
) -> bool:
    """Is this incoming live observation from EARLIER in the game than the row?

    ``True`` when both sides are locatable AND the incoming one is strictly
    earlier — the one case where accepting the write is guaranteed to move the
    served state backwards in front of a reader — or, at a position tie, when
    the four scores are all readable and the incoming one takes a run or a
    point off a side (#6251 for innings, #6056 for a stopped clock; the module
    note says why that is not the monotonic clamp that was rejected).

    Every other case is ``False``: this function's job is to refuse proven
    reversions, not to gatekeep live updates. The four score arguments are
    keyword-only and default to absent, so a caller that does not write scores
    — and therefore cannot revert one — asks the same question it always did.

    ``incoming_is_authority`` exempts the SPAN TIE-BREAK — see
    `_authority_is_correcting_itself` — and one case of the strictly-earlier
    rule: an authority scoreboard strictly ahead of the row's, which proves the
    row's position is the stale value (#9020,
    `_authority_scoreboard_is_ahead_of_the_row`). From any other feed the
    strictly-earlier rule is unchanged.

    ``stored_authority_score_age_seconds`` is how long ago the AUTHORITY
    observed the row's score, or ``None`` when the row's score is not the
    authority's. It is consulted only when either position is unplaceable —
    see `_unplaced_secondary_would_regress_a_fresh_authority_score`.
    """
    incoming = live_progress_position(incoming_period, incoming_clock)
    stored = live_progress_position(stored_period, stored_clock)
    if incoming is None or stored is None:
        return _unplaced_secondary_would_regress_a_fresh_authority_score(
            incoming_is_authority,
            stored_authority_score_age_seconds,
            stored_home_score,
            stored_away_score,
            incoming_home_score,
            incoming_away_score,
        )
    if incoming < stored:
        return not _authority_scoreboard_is_ahead_of_the_row(
            incoming_is_authority,
            stored_home_score,
            stored_away_score,
            incoming_home_score,
            incoming_away_score,
        )
    if incoming == stored and _position_names_a_span(
        stored_period
    ) == _position_names_a_span(incoming_period):
        if _authority_is_correcting_itself(incoming_is_authority):
            return False
        return _score_would_regress(
            stored_home_score,
            stored_away_score,
            incoming_home_score,
            incoming_away_score,
        )
    return False


#: The shortest regulation period any countdown sport we carry plays (WNBA and
#: FIBA quarters are ten minutes; NFL/NCAAF quarters are fifteen, NBA twelve,
#: hockey periods twenty). Used ONLY to bound game time elapsed across a period
#: boundary from BELOW, so a sport with longer periods is never over-refused —
#: its real elapsed time is at least this much.
_MIN_REGULATION_PERIOD_SECONDS = 600
#: How far a new reading may outrun the wall clock before it is refused. Covers
#: ESPN's scoreboard serving a reading a little stale on one pass and fresh on
#: the next, and the anchor being stamped at transaction start rather than at
#: fetch time. A real rollover reading outruns by five minutes or more (below).
WALL_CLOCK_SLACK_SECONDS = 90
#: Where the sport IS known, its regulation period length tightens the bound.
#: Prefix-keyed on `Sport.key`; anything unlisted falls back to the floor above.
_REGULATION_PERIOD_SECONDS_BY_SPORT_PREFIX = (
    ("americanfootball_", 900),
    ("basketball_nba", 720),
    ("icehockey_", 1200),
)


def regulation_period_seconds_at_least(sport_key: str | None) -> int:
    """The shortest regulation period ``sport_key`` can be playing, in seconds."""
    key = str(sport_key or "")
    for prefix, seconds in _REGULATION_PERIOD_SECONDS_BY_SPORT_PREFIX:
        if key.startswith(prefix):
            return seconds
    return _MIN_REGULATION_PERIOD_SECONDS


def _countdown_regulation_position(
    period: str | None, game_clock: str | None
) -> tuple[int, float] | None:
    """``(period_number, seconds_remaining)`` for a regulation countdown reading.

    ``None`` for anything else — innings, overtime, halftime, a terminal label,
    or a reading with no clock — which the caller treats as no evidence.
    Overtime is excluded on purpose: its length varies by sport and competition
    (NFL regular-season 10:00, college football no running clock at all), so no
    lower bound on its elapsed time is safe to state.
    """
    if not period:
        return None
    text = str(period).strip()
    if not text or _TERMINAL_LABEL_RE.search(text) or _OVERTIME_RE.search(text):
        return None
    end_of = _END_OF_PERIOD_RE.search(text)
    if end_of:
        return (int(end_of.group(1)), 0.0)
    countdown = _COUNTDOWN_PERIOD_RE.search(text)
    if not countdown:
        return None
    remaining = _clock_remaining_seconds(text, game_clock)
    if remaining is None:
        return None
    return (int(countdown.group(1)), float(remaining))


def game_seconds_elapsed_at_least(
    stored_period: str | None,
    stored_clock: str | None,
    incoming_period: str | None,
    incoming_clock: str | None,
    *,
    period_seconds: int = _MIN_REGULATION_PERIOD_SECONDS,
) -> float | None:
    """A LOWER bound on game time that passed between two countdown readings.

    ``None`` unless both readings are regulation countdown positions and the
    incoming one is strictly later. Within one period the answer is exact
    (``stored_remaining - incoming_remaining``). Across a boundary the stored
    period must run out, every period in between must be played, and the new
    one must have run down to its clock — the last two are counted at
    ``period_seconds``, which defaults to the shortest regulation length any
    sport plays, so the bound holds for all of them without knowing which sport
    this is (`regulation_period_seconds_at_least` tightens it when the sport is
    known).
    """
    stored = _countdown_regulation_position(stored_period, stored_clock)
    incoming = _countdown_regulation_position(incoming_period, incoming_clock)
    if stored is None or incoming is None:
        return None
    (s_period, s_remaining), (i_period, i_remaining) = stored, incoming
    if i_period == s_period:
        elapsed = s_remaining - i_remaining
        return elapsed if elapsed > 0 else None
    if i_period < s_period:
        return None
    return (
        s_remaining
        + (i_period - s_period - 1) * period_seconds
        + max(0.0, period_seconds - i_remaining)
    )


def clock_outruns_wall_time(
    stored_period: str | None,
    stored_clock: str | None,
    incoming_period: str | None,
    incoming_clock: str | None,
    wall_seconds: float | None,
    *,
    period_seconds: int = _MIN_REGULATION_PERIOD_SECONDS,
) -> bool:
    """Would accepting this reading make the game clock run faster than time?

    #9020. A game clock can stop; it cannot run faster than the wall clock. So
    if the row has stood at its position since ``wall_seconds`` ago, an incoming
    reading that places the game more than that much game time later (plus
    `WALL_CLOCK_SLACK_SECONDS`) is not a real reading of this game. ESPN
    publishes exactly that at quarter rollovers — the new quarter's label with
    the old quarter's clock:

        SMU 15316003, espn_snapshots:
          03:29:32  End of 3rd Quarter
          03:30:32  End of 3rd Quarter
          03:31:32  4:38 - 4th Quarter   <- 10:22 of game clock in 2 wall minutes
          03:32:32  4:38 - 4th Quarter
          03:33:32  14:59 - 4th Quarter  <- the real one

    Once the row takes such a reading, every correct reading after it sits
    "earlier in the game" and the #6056 guard refuses it; the clock sticks until
    a score or the real clock passes under the bad value. Oregon at USC showed a
    reader Q4 1:27 on the hero and Q4 ~9:51 on the chart, one minute apart.

    ``False`` whenever anything is unknown — an unplaceable reading, a backwards
    reading (the #6056 guard's business, not this one's), or no anchor time.
    This refuses only what is physically impossible; it is not a clamp.
    """
    if wall_seconds is None:
        return False
    elapsed = game_seconds_elapsed_at_least(
        stored_period, stored_clock, incoming_period, incoming_clock,
        period_seconds=period_seconds,
    )
    if elapsed is None:
        return False
    return elapsed > max(0.0, float(wall_seconds)) + WALL_CLOCK_SLACK_SECONDS

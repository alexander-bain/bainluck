"""An anchored row may not disagree with its own anchor about when the game starts.

#2693 / #2697, lane1/066.  ``events.espn_id`` is an identity claim: *this row
is that ESPN game*.  Everything downstream dereferences it — scores, status,
the clock, win probability.  This module answers the one question nobody was
asking of it: **does the row agree with the authority about the kickoff?**

═══ THE CASE THIS WAS BUILT ON, MEASURED BEFORE A LINE OF IT EXISTED ═══

NFL Week 1 opens Thursday 2026-09-10.  On 2026-09-03 all 34 upcoming NFL rows
carried an ESPN anchor (34/34, every one distinct — no twins, nothing
unanchored), and Week 1 still showed **18 games instead of 16**.  Two rows had
the right anchor, the right team names, and a kickoff belonging to a different
week::

    E14780595  SF 49ers @ LA Chargers   espn 401873124
        ours 2026-09-11 00:35Z   ESPN 2026-12-18 01:15Z   (Week 15, 98 days)
    E14781140  ARI Cardinals @ LA Rams  espn 401873004
        ours 2026-09-13 20:25Z   ESPN 2026-10-18 20:05Z   (Week 6, 35 days)

Each sat beside the genuine Week 1 fixture for the same away team (49ers @
**Rams**, Cardinals @ **Chargers**), both correct.  It looks like the SoFi
Stadium Rams/Chargers mixup and it is not: the team names match ESPN exactly.
It is a date bug wearing a valid anchor.  A 49ers fan a week before kickoff saw
their team playing twice.

═══ WHY NOTHING WAS EVER GOING TO CATCH IT ═══

``sync_scheduled_events`` already contains the right suspicion.  When our start
and ESPN's differ beyond the same-game window it REFUSES the correction and
logs *"the espn_id on this row points at a different game (#1947)"*.  That
refusal never fired here, and could not have:

**every ESPN pass is driven by today's scoreboard.**  ``espn_events`` is the
slate for the current date, and a row is only visited if its anchor is on that
slate (or its teams are).  An anchor pointing at December is on no slate we
will fetch until December.  So a row can carry a start that its own anchor
contradicts by three months and be invisible to every pass, in both directions,
indefinitely.

The fix is therefore not a better rule inside the scoreboard pass.  It is to
**dereference the anchor by id** — ask ESPN what game ``401873124`` actually is
— which is what ``app/tasks/reconcile_anchor_schedule`` does with the verdicts
below.

═══ WHY THE AUTHORITY MOVES US, RATHER THAN THE ANCHOR BEING REVOKED ═══

When our clock and the authority's disagree, exactly one of two things is
wrong, and the existing #1947 log asserts the second:

(a) our ``commence_time`` is wrong — the row is the game ESPN names, misdated;
(b) our ``espn_id`` is wrong — the row is some other fixture.

The teams decide between them, and only the teams.  If our stored names match
ESPN's competitors then (a) holds: it is that game, misdated, and the authority
owns the date.  If they do not, this module writes nothing — that is (b), it is
``authority-id-collisions``' question, and moving a start time to "fix" a
mis-anchor would drag a real fixture onto another game's clock.

"Match" is an EXACT comparison between two deliberately wide vocabularies, not a
fuzzy one (``authority_name_forms``, #2792).  It has to be wide: measured over
685 anchored rows on 2026-09-03, a strict reading of ESPN's printed strings
disagreed with 52 of them and **51 were the same fixture spelled differently** —
``UMass``/``Massachusetts``, ``Houston Dynamo``/``Houston Dynamo FC``,
``Hawthorn Hawks`` against an ESPN ``displayName`` of bare ``Hawthorn``.  That
shortfall cost only reach, because a disagreement writes nothing; but the reach
it cost was most of MLS and every FCS visitor.  Widening it left 17 refusals,
16 genuine synonyms and one real mis-anchor.

Deciding on names rather than on ``teams.espn_id`` is not a preference; the id
channel is measurably poisoned (1,204 of 1,469 team rows sit in a colliding
``(sport, espn_id)``).  The argument in full, and the rule itself, are
``authority_id_collisions._teams_agree``, imported here rather than restated —
two copies of an identity rule is how the two rails come to disagree about who
a row is.

═══ EVERY REFUSAL IS A SENTENCE, AND SILENCE IS NEVER AGREEMENT ═══

A verdict of :data:`AGREES` means the authority answered and matched.  An
authority that did not answer yields :data:`NO_ANSWER`, never agreement
(gotcha #53): a dark ESPN and a row that is fine produce the same empty body,
and collapsing them would let an outage read as a clean bill of health.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from app.utils.authority_id_collisions import (
    AuthorityRecord,
    CandidateRow,
    _teams_agree,
)
from app.utils.espn_tennis_anchor import SETTLED_STATUSES
from app.utils.game_pairing import SAME_GAME_MAX_SEPARATION, Pairing, pair_verdict
from app.utils.start_time_authority import provider_may_set_start

__all__ = [
    "AGREES",
    "AUTHORITY_MOVES_US",
    "NO_ANSWER",
    "REFUSED_COMPLETED",
    "REFUSED_SETTLED",
    "REFUSED_OUTRANKED",
    "SAME_START_TOLERANCE_S",
    "SCHEDULE_VERDICTS",
    "AnchoredRow",
    "is_midnight_placeholder_move",
    "is_same_game_time_change",
    "ScheduleDecision",
    "schedule_decision",
    "summarize_decisions",
]

#: How far our start may sit from the authority's and still be the same clock.
#: Five minutes, the same tolerance every existing ESPN commence-time
#: correction uses (``espn_helpers`` in three places), so this rail cannot
#: disagree with the live pass about what "already agrees" means. It absorbs
#: ESPN restating a start to the minute; it does not absorb a week.
SAME_START_TOLERANCE_S = 300

AGREES = "agrees"
AUTHORITY_MOVES_US = "authority_moves_us"
NO_ANSWER = "no_answer"
#: The anchor names a different fixture. Writing nothing is the whole point:
#: this is ``authority-id-collisions``' question, not a schedule question.
TEAMS_DISAGREE = "teams_disagree"
REFUSED_COMPLETED = "refused_completed"
REFUSED_SETTLED = "refused_settled"
#: The row's start came from a provider the registry ranks at or above ESPN.
REFUSED_OUTRANKED = "refused_outranked"

#: The provider this rail writes as — the ``commence_time_source`` it stamps,
#: and the name it is ranked under when asking whether it may.
AUTHORITY_SOURCE = "espn"

SCHEDULE_VERDICTS = (
    AGREES,
    AUTHORITY_MOVES_US,
    TEAMS_DISAGREE,
    NO_ANSWER,
    REFUSED_COMPLETED,
    REFUSED_SETTLED,
    REFUSED_OUTRANKED,
)


@dataclass(frozen=True)
class AnchoredRow:
    """One ``events`` row that carries an authority id, as this rule needs it.

    Deliberately NOT :class:`CandidateRow`: that type is the collisions rail's
    view of a row (which team ids it carries, how it ranks against its twins),
    and this rule needs three fields it does not have — the status, the
    completion stamp and the provenance of the start time. It is converted to
    one only to call the shared team-agreement rule.
    """

    event_id: int
    sport_key: str
    home_team_name: str
    away_team_name: str
    espn_id: str
    commence_time: Optional[datetime] = None
    status: Optional[str] = None
    completed_at: Any = None
    commence_time_source: Optional[str] = None

    def as_candidate(self) -> CandidateRow:
        return CandidateRow(
            event_id=self.event_id,
            sport_key=self.sport_key,
            home_team_name=self.home_team_name,
            away_team_name=self.away_team_name,
            commence_time=self.commence_time,
        )


@dataclass(frozen=True)
class ScheduleDecision:
    """One row's verdict, and the write it authorises — which is usually none."""

    event_id: int
    espn_id: str
    verdict: str
    reason: str
    ours: Optional[datetime] = None
    theirs: Optional[datetime] = None
    delta_seconds: Optional[int] = None
    #: ESPN's label for the game, carried so a plan can be reviewed without a
    #: second call to the authority.
    authority_label: str = ""
    #: Observed, never a decider. ESPN listing the sides the other way round is
    #: still the same fixture, so it does not change the verdict — but a row
    #: whose orientation disagrees with the authority is worth seeing.
    orientation_inverted: bool = False
    #: The row's own sport and status, for the two automatic classes below.
    sport_key: str = ""
    status: str | None = None
    #: The columns to move. Empty for every verdict except
    #: :data:`AUTHORITY_MOVES_US`.
    write: dict[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.write is None:
            object.__setattr__(self, "write", {})


def _delta(ours: Optional[datetime], theirs: Optional[datetime]) -> Optional[int]:
    if ours is None or theirs is None:
        return None
    return int(abs((ours - theirs).total_seconds()))


def schedule_decision(
    row: AnchoredRow,
    record: Optional[AuthorityRecord],
    *,
    tolerance_s: int = SAME_START_TOLERANCE_S,
) -> ScheduleDecision:
    """What the authority's answer means for this row's start time. Pure.

    The refusals are ordered most-certain-first, and each one is a reason a
    person can act on rather than a silent ``continue``:

    1. **No usable answer** — no record, a record missing a side, or a record
       with no date. All three are absences, and an absence is not agreement
       (gotcha #53).
    2. **We have no start of our own** — nothing to compare, and inventing one
       from the authority is a different rail's job (this one corrects a
       disagreement; it does not fill a blank).
    3. **The row is finished** — ``completed_at`` set, or a settled status.
       Moving the start of a game that has already been played rewrites history
       for every chart that has drawn it, and risks the
       ``completed_at >= commence_time`` invariant (gotcha #46) whose violation
       is a P1 by standing rule. Strictly stronger than the existing
       ``commence_correction_inverts_completion`` guard, which only refuses the
       moves that would invert it.
    4. **A provider ESPN does not outrank set our start** — the registry's one
       start-time ranking (``event_registry.commence_time_write_authorized``,
       asked through ``start_time_authority.provider_may_set_start``, #8653).
       Today that is ``mlb_schedule_repair``. This clause used to refuse
       StatPal instead, copying ``espn_helpers``' precedence, which had the
       ranking upside down: a Cubs–Red Sox doubleheader page served StatPal's
       stale 3:05 first pitch over ESPN's 2:30. A rail with its own precedence
       is how two rails come to disagree about one row's clock.
    5. **The teams disagree** — the anchor names a different fixture, so the
       disagreement is about identity, not about the clock. Reported, never
       written. See the module docstring.

    Only then does the clock decide, and only two answers remain: inside the
    tolerance it :data:`AGREES`, outside it the authority moves us.
    """
    espn_id = row.espn_id
    if record is None or not record.usable:
        return ScheduleDecision(
            event_id=row.event_id,
            espn_id=espn_id,
            verdict=NO_ANSWER,
            reason="the authority did not answer for this id, or named only one side",
            ours=row.commence_time,
        )
    if record.starts_at is None:
        return ScheduleDecision(
            event_id=row.event_id,
            espn_id=espn_id,
            verdict=NO_ANSWER,
            reason="the authority answered but published no start time",
            ours=row.commence_time,
            authority_label=record.label,
        )
    if row.commence_time is None:
        return ScheduleDecision(
            event_id=row.event_id,
            espn_id=espn_id,
            verdict=NO_ANSWER,
            reason="the row has no start time to compare; filling a blank is not this rail",
            theirs=record.starts_at,
            authority_label=record.label,
        )

    common = {
        "event_id": row.event_id,
        "espn_id": espn_id,
        "ours": row.commence_time,
        "theirs": record.starts_at,
        "delta_seconds": _delta(row.commence_time, record.starts_at),
        "authority_label": record.label,
        "sport_key": row.sport_key,
        "status": row.status,
    }

    if row.completed_at is not None:
        return ScheduleDecision(
            **common,
            verdict=REFUSED_COMPLETED,
            reason="the row carries a completed_at; moving a played game's start rewrites history",
        )
    if row.status in SETTLED_STATUSES:
        return ScheduleDecision(
            **common,
            verdict=REFUSED_SETTLED,
            reason=f"the row is {row.status}; the authority does not re-date a settled game",
        )
    if not provider_may_set_start(row.commence_time_source, AUTHORITY_SOURCE):
        return ScheduleDecision(
            **common,
            verdict=REFUSED_OUTRANKED,
            reason=(
                f"{row.commence_time_source} set this start and ESPN does not "
                "outrank it (registry start-time ranking)"
            ),
        )

    agrees, inverted, _channel = _teams_agree(row.as_candidate(), record)
    if not agrees:
        return ScheduleDecision(
            **common,
            verdict=TEAMS_DISAGREE,
            reason=(
                f"the anchor names {record.label or 'another fixture'}, not "
                f"{row.away_team_name} at {row.home_team_name} — an identity "
                "question for authority-id-collisions, not a clock one"
            ),
        )

    if common["delta_seconds"] is not None and common["delta_seconds"] <= tolerance_s:
        return ScheduleDecision(
            **common,
            verdict=AGREES,
            reason="within the same-start tolerance",
            orientation_inverted=inverted,
        )

    return ScheduleDecision(
        **common,
        verdict=AUTHORITY_MOVES_US,
        reason=(
            "same teams, different clock — the row is that game, misdated, and "
            "the authority owns the date"
        ),
        orientation_inverted=inverted,
        write={
            "commence_time": record.starts_at,
            # Stamped because it becomes true with this write, and because both
            # rows this rail was built on ALREADY claimed 'espn' while
            # disagreeing with ESPN by three months. The provenance column is
            # only worth anything if the thing that sets it also checked.
            "commence_time_source": AUTHORITY_SOURCE,
        },
    )


#: Where the placeholder lives. ESPN (and our rows copied from it) stand a
#: fixture whose time is not yet announced at exactly midnight Eastern on its
#: date — 04:00Z in summer, 05:00Z in winter — so the test is on the Eastern
#: wall clock, never on a UTC hour.
PLACEHOLDER_ZONE = ZoneInfo("America/New_York")
PLACEHOLDER_WALL_CLOCK = time(0, 0, 0)


def is_midnight_placeholder_move(decision: ScheduleDecision) -> bool:
    """Is this move ONLY the announcement of a time the row was holding a place for?

    #3023. The one class the nightly sentinel may apply without a person. The
    rail's attended apply exists because its moves are large — 98 days in the
    charter case — and a reviewer should see them. This class is the opposite
    shape: the row already names the right game on the right Eastern date, it
    just carries midnight as a stand-in, and ESPN has since published the real
    time. The scheduled ESPN pass refuses the move (it is wider than the #1947
    12-hour window) and the live pass only makes it on game day, so without
    this the stand-in sits on the page from announcement to game day — and for
    NHL/NFL a StatPal-created row beside it prints the game twice.

    Every clause is required, and each one is a way the move could be bigger
    than "fill in the announced time":

    * the verdict is :data:`AUTHORITY_MOVES_US` — so the anchor is the row's own,
      the teams agree, the row is unfinished and ESPN outranks its clock;
    * our start is **exactly** 00:00:00 Eastern — a real 12:05 AM kickoff, or
      any other time, is somebody's actual answer and stays attended;
    * ESPN's start is on the **same Eastern date** (so, necessarily, later) —
      a move to another day is a re-date, not an announcement;
    * the orientation is not inverted — a row listing the sides the other way
      round from its authority is worth a person's look before we touch it.
    """
    if decision.verdict != AUTHORITY_MOVES_US or decision.orientation_inverted:
        return False
    ours, theirs = decision.ours, decision.theirs
    if ours is None or theirs is None or ours.tzinfo is None or theirs.tzinfo is None:
        return False
    ours_et = ours.astimezone(PLACEHOLDER_ZONE)
    theirs_et = theirs.astimezone(PLACEHOLDER_ZONE)
    # "Later" needs no clause of its own: nothing on the same Eastern date
    # precedes its midnight, and an equal time is AGREES, not a move.
    return ours_et.time() == PLACEHOLDER_WALL_CLOCK and theirs_et.date() == ours_et.date()


#: How far a football or soccer start may move and still be the same game (#2978).
#: Two of those sides never meet twice in two days, so a match moved from Saturday to
#: Sunday is still that match. Every other sport keeps the twelve hours the daily ESPN
#: pass uses (:data:`~app.utils.game_pairing.SAME_GAME_MAX_SEPARATION`): in basketball,
#: hockey and baseball the next day can hold another game of the same pair.
ONE_MEETING_IN_TWO_DAYS = timedelta(hours=48)
_ONE_MEETING_SPORTS = ("americanfootball_", "soccer_")


def is_same_game_time_change(decision: ScheduleDecision) -> bool:
    """Did ESPN change the time of an upcoming game that is clearly the same game?

    #2978, the second class the nightly sentinel may apply without a person. The daily
    ESPN pass already follows these changes, but only for games on today's board, so a
    kickoff ESPN moved days ahead stayed wrong until game day: on Dec 22 2026 Chiefs at
    Chargers still said Sunday Jan 3 while ESPN had Saturday Jan 2 at 5 PM Pacific.

    Every clause is required:

    * the verdict is :data:`AUTHORITY_MOVES_US`: the anchor is the row's own, the teams
      agree, the row is unfinished and ESPN outranks its clock;
    * the row is still ``scheduled``: a game under way has its own rails;
    * the sides are not reversed: that row is worth a person's look first;
    * ESPN's start is not exactly midnight Eastern, its stand-in for "not announced".
      Taking it would put a stand-in over a real time;
    * the two starts are one game by :func:`~app.utils.game_pairing.pair_verdict`,
      within the sport's window above.
    """
    if decision.verdict != AUTHORITY_MOVES_US or decision.orientation_inverted:
        return False
    if decision.status != "scheduled" or decision.theirs is None:
        return False
    if decision.theirs.astimezone(PLACEHOLDER_ZONE).time() == PLACEHOLDER_WALL_CLOCK:
        return False
    window = (
        ONE_MEETING_IN_TWO_DAYS
        if decision.sport_key.startswith(_ONE_MEETING_SPORTS)
        else SAME_GAME_MAX_SEPARATION
    )
    return pair_verdict(decision.ours, decision.theirs, window) is Pairing.SAME


def summarize_decisions(decisions) -> dict[str, Any]:
    """Counts by verdict, plus the moves, for an operator line and a plan.

    Every verdict in :data:`SCHEDULE_VERDICTS` is present with a zero rather
    than omitted. A missing key and a measured zero read identically to a
    consumer, and this summary is what a reviewer decides to apply on.
    """
    decisions = list(decisions)
    by_verdict = {verdict: 0 for verdict in SCHEDULE_VERDICTS}
    for decision in decisions:
        by_verdict[decision.verdict] = by_verdict.get(decision.verdict, 0) + 1
    return {
        "examined": len(decisions),
        "by_verdict": by_verdict,
        "moves": [
            {
                "event_id": d.event_id,
                "espn_id": d.espn_id,
                "ours": d.ours.isoformat() if d.ours else None,
                "theirs": d.theirs.isoformat() if d.theirs else None,
                "delta_days": round((d.delta_seconds or 0) / 86400.0, 2),
                "authority": d.authority_label,
            }
            for d in decisions
            if d.verdict == AUTHORITY_MOVES_US
        ],
    }

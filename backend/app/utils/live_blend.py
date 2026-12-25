"""The one decision that turns a venue's outcome prices into a blend reading.

Queue 460. `Event.win_probability_sources` is the number every card and every
hero renders, and until this module existed exactly one writer could move it:
the 120-second `poll_live_prediction_markets` pass. The Kalshi WebSocket dyno
has been streaming sub-second prices into `futures_outcomes.current_probability`
the whole time — measured 2026-08-30, 4 of 10 live outcomes moved inside a 25s
window — and not one of those moves reached the blend. The fast lane stopped one
table short of the number.

The fix is to let the WS dyno stamp the blend too. That immediately raises the
question this module answers: **the poll and the fast lane must compute the same
number from the same rows, or the hero flickers between two writers' opinions
every two minutes.** So the decision is extracted here, once, and both callers
use it. A second copy of this arithmetic is the #1951 failure mode — a drifted
predicate does not throw, it just quietly disagrees with itself.

WHAT IS AND IS NOT IN HERE. This is the *pure* half: given the markets and
outcomes already loaded for one (event, source) pair, what home probability does
that source assert? It does no I/O, so it is testable without a database and it
cannot be the thing that makes a 2-second flush loop slow. The impure half — the
inversion cross-check against sportsbook consensus, and the JSONB stamp itself —
stays with its callers, because the two callers legitimately differ there (the
poll can afford a per-event consensus query every 120s; the fast lane caches
that verdict, see `app/tasks/live_blend_refresh.py`).

DUCK-TYPED ON PURPOSE. `market` and `outcome` are whatever the caller loaded —
ORM rows in both live callers. The attributes read are named in
`MarketOutcomes`, and nothing here writes to them. That keeps the extraction
faithful: the poll's behaviour is unchanged because it is literally the same
expression, moved.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from app.utils.content_understanding import (
    semantic_type_for_market,
    venue_label_refutes_full_contest_winner,
)
from app.utils.game_market_class import (
    classify_game_market_class,
    competition_prefix_tail,
    outcomes_refute_game_winner,
)
from app.utils import prediction_market_matching as _pmm
from app.utils.prediction_market_matching import (
    _strip_category_prefix,
    extract_matchup_with_ticker_fallback,
    feeds_win_prob_blend,
    find_moneyline_outcome,
    find_three_way_partition,
)
from app.utils.probability_eligibility import (
    EligibilityRecord,
    MarketRef,
    verified_record,
)
from app.utils.settledness import market_assigned_settled


# The rule name every record minted here carries, qualified by the issue that
# defines the gate's behaviour. A stored record has to stay legible after the
# function is edited, and "admissible_as_blend_speaker" alone would not say
# WHICH admissible_as_blend_speaker — the per-source asymmetry it grew in #5031
# is the difference between a record that means something and one that does not.
BLEND_ADMISSION_RULE = "live_blend.admissible_as_blend_speaker@5031"


def _market_ref(market: Any) -> MarketRef:
    """One contributing market as the record's evidence pointer.

    `getattr` for the same reason the speaker's own ids use it: this function is
    called on whatever the caller's ORM row or test double exposes, and a missing
    attribute must degrade to "no id" rather than raise on the write path.
    """
    return MarketRef(
        market_id=getattr(market, "id", None),
        source_market_id=getattr(market, "external_id", None),
    )


@dataclass(frozen=True)
class MarketOutcomes:
    """One linked market plus the outcomes already loaded for it.

    ``market`` must expose ``id``, ``source``, ``external_id`` and ``name``, and
    should expose ``llm_sport_category`` (:func:`market_prices_a_draw`).
    ``outcomes`` items must expose ``rank``, ``name`` and ``current_probability``
    (``find_moneyline_outcome`` reads the latter two).

    ``event_commence_time`` is the EVENT's kickoff, and it is a field here rather
    than an attribute read off ``market`` because the market row does not carry
    it. Measured on production 2026-09-12 17:0xZ over every linked market on a
    `status='live'` event: `futures_markets.commence_time` agrees with
    `events.commence_time` to within five minutes on **21 of 337** Polymarket
    rows and **52 of 477** Kalshi rows, and is off by more than an hour on 315
    and 375 of them respectively. It is the market's own clock — for Kalshi
    routinely the CLOSE time (gotcha #14) — so it cannot stand in for kickoff.

    It defaults to None, which is "no evidence", and the observation gate that
    reads it abstains on None. A construction site that does not supply it keeps
    exactly the behaviour it has today rather than silently acquiring a gate.

    ``event_has_result`` is TRI-STATE and that is the whole point (#5820): True
    = the event carries a `completed_at`, False = we have measured that it does
    NOT, None = the caller did not say. Only False arms the settled-speaker
    clause. Collapsing None into False would arm the gate at every construction
    site that has never heard of it — the opposite of the rule above — and
    collapsing it into True would disarm it everywhere; the signal downstream
    needs is exactly the distinction between "no result" and "not measured".
    """

    market: Any
    outcomes: Sequence[Any]
    event_commence_time: Optional[datetime] = None
    event_has_result: Optional[bool] = None


def is_game_winner_market(market: Any) -> bool:
    """Whether this market's YES side is a game winner that feeds the blend.

    Only Kalshi is gated: its tickers distinguish game winners from spreads,
    totals and props, and `feeds_win_prob_blend` is the measured admission rule.
    Polymarket game markets arrive already decomposed, so the source itself
    carries no equivalent signal and the caller's linkage is trusted — which is
    exactly how the poll has always treated it.
    """
    if market.source != "kalshi" or not market.external_id:
        return False
    return feeds_win_prob_blend(market.external_id)


def select_primary_market(group: Sequence[MarketOutcomes]) -> Optional[MarketOutcomes]:
    """Pick the one market in a (event, source) group that speaks for the source.

    Kalshi mints a separate binary market per team ("Celtics win?" and
    "76ers win?"), both linked to the same event. A game-winner market always
    beats a non-game-winner; among equals the lowest market id wins, so the
    choice is stable across passes rather than dependent on row order.
    """
    if not group:
        return None
    primary = group[0]
    for candidate in group[1:]:
        primary_is_gw = is_game_winner_market(primary.market)
        candidate_is_gw = is_game_winner_market(candidate.market)
        if candidate_is_gw and not primary_is_gw:
            primary = candidate
        elif primary_is_gw == candidate_is_gw and candidate.market.id < primary.market.id:
            primary = candidate
    return primary


@dataclass(frozen=True)
class BlendReading:
    """What one source asserts about one event, plus the row it came from.

    Callers need more than the number: the poll stamps the originating outcome's
    name and raw YES price into the snapshot's ``game_state``, which is the audit
    trail for "why did the blend say that". Returning the number alone would have
    forced the caller to re-find the outcome and risk finding a different one.

    ``eligibility`` (CU-4, #5311) is that same audit trail in the form a READER
    can use. `game_state` lives on a different table, is written only when the
    caller asks for a snapshot, and no serve-time path joins it — so the evidence
    sits beside the published number and not on it. This field is minted here,
    by the gate that admitted the speaker, so it cannot disagree with the gate;
    a caller stamping the JSONB passes it straight to `stamp_source_reading`.
    """

    home_probability: float
    market: Any
    outcome: Any
    yes_probability: float
    devigged: bool
    eligibility: Optional[EligibilityRecord] = None
    #: EVERY outcome row that moved ``home_probability``, speaker first (#5661,
    #: CERT-2745). ``outcome`` names the row the number is ATTRIBUTED to, and on
    #: a devig that is only half of it: the published figure is the mean of two
    #: rows that are fetched per market and therefore age independently. A
    #: caller stamping an observation time off ``outcome`` alone would assert
    #: the composite was seen when its FRESHER half was seen — the same
    #: over-claim as #4028, one level up, and reachable exactly when a partial
    #: refresh leaves the group mixed-age.
    #:
    #: Defaults to ``()`` so a reading built anywhere else is unchanged; callers
    #: fall back to ``(outcome,)``, which is what a single-market reading means.
    contributing_outcomes: tuple = ()

    #: THE OTHER TWO MEMBERS, when the speaker priced a THREE-WAY game (#6277).
    #:
    #: Until these existed the only arithmetic a writer had for the second slot
    #: was ``1 - home_probability``, and on a soccer game winner that is not the
    #: away team's price — it is ``P(not home)``, the opposition price plus the
    #: whole draw. Measured: exact on 230/230 four-day Kalshi snapshots carrying a
    #: ``Tie`` member, and 21 of the 45 fully-priced cards printed the WRONG
    #: FAVOURITE off it. The fix could not live at the three call sites because
    #: the number they needed was not in this object; it had to be put here.
    #:
    #: BOTH ARE ``None`` TOGETHER OR NEITHER IS. A partition is only published
    #: when :func:`find_three_way_partition` proved one (see its docstring: a
    #: coherent sum, one member a side, the caller's own home row the anchor), so
    #: there is no state where the away price is known and the draw is not. A
    #: caller may therefore test either one and get the same answer, and a
    #: consumer reading ``home + away + draw`` gets a partition or gets nothing.
    #:
    #: ``None`` on every two-way source and on every devig — see
    #: :func:`compute_source_home_probability` for why a devigged composite
    #: cannot carry one.
    away_probability: Optional[float] = None
    draw_probability: Optional[float] = None
    #: The admitted reading is its unique home-named outcome's raw quote,
    #: not a complement or composite. This proves home orientation only: it
    #: does not assert an away/draw partition (#8814).
    named_home_quote: bool = False
    #: Both actual contributors prove the home-oriented composite, including
    #: positive two-way contract evidence for any away complement (#8814).
    named_two_way_devig: bool = False


def has_named_three_way_partition(reading: BlendReading) -> bool:
    """The resolver already proved named home/away members and a coherent sum.

    These two fields are populated only by ``find_three_way_partition``;
    they are absent for binary, complemented and devigged readings. Price
    disagreement with another provider cannot overturn that identity proof.
    """
    return (
        getattr(reading, "away_probability", None) is not None
        and getattr(reading, "draw_probability", None) is not None
    )


def has_proven_home_orientation(reading: BlendReading) -> bool:
    """Named-side provenance outranks a price-based orientation guess."""
    return (
        has_named_three_way_partition(reading)
        or getattr(reading, "named_home_quote", False)
        or getattr(reading, "named_two_way_devig", False)
    )


def home_side_nameable(group: Sequence[MarketOutcomes], home_team_name: str) -> bool:
    """#11909: whether ANY reading of ``group`` could ever prove its home
    orientation (`has_proven_home_orientation`).

    Every proof needs an outcome row the side test (`_outcome_names_team`)
    reads as the home side: `named_home_quote` and `named_two_way_devig` ask
    `_is_unique_named_home_quote` of a home row, and a three-way partition
    needs exactly one home member. With no such row in any market of the
    group no price can prove it; only new outcome names could. Specimen: Bax
    v Cadenasso (event 15340299, Nov 3), legs "Florent Bax" / "Lorenzo
    Cadenasso": "Bax" is too short for the side test, so only the away leg
    names a side. A necessary condition only: True says nothing about
    whether a proof holds now.
    """
    if not home_team_name:
        return False
    return any(
        getattr(row, "name", None)
        and _pmm._outcome_names_team(row.name, home_team_name)
        for entry in group or ()
        for row in entry.outcomes
    )


def _is_unique_named_home_quote(
    entry: MarketOutcomes, outcome: Any, home_team_name: str, away_team_name: str
) -> bool:
    """Use the resolver's identity rules, retaining ambiguous binary safeguards."""
    named_home = [
        candidate
        for candidate in entry.outcomes
        if candidate.name
        and _pmm._outcome_names_team(candidate.name, home_team_name)
        and not _pmm._outcome_names_team(candidate.name, away_team_name)
    ]
    return len(named_home) == 1 and named_home[0] is outcome


def _is_named_two_way_devig(
    contributors: Sequence[tuple[MarketOutcomes, float, Any, float]],
    home_team_name: str,
    away_team_name: str,
) -> bool:
    """Prove both selected rows AND their transformations, never just the primary.

    Kalshi's full-game NBA per-team pair and the explicitly identified
    bundled ATP Challenger winner pair are positively two-way here. A
    named away row alone does not prove its complement is home: an unknown
    contract or a draw-bearing game cannot borrow this proof. Other series
    retain their existing safeguards until their format is established.
    """
    from app.utils.venue_settlement import _names_a_draw

    if len(contributors) != 2:
        return False
    bundled = contributors[0][0] is contributors[1][0]
    container = (getattr(contributors[0][0].market, "external_id", None) or "").upper()
    bundled = (bundled and container.startswith("KXATPCHALLENGERMATCH-")
               and len(container.split("-")) == 2
               and len(contributors[0][0].outcomes) == 2)
    fixture = None
    suffixes = set()
    sides = set()
    for entry, home_prob, outcome, yes_prob in contributors:
        identity = getattr(outcome if bundled else entry.market, "external_id", None) or ""
        if bundled and not identity.upper().startswith(container + "-"):
            return False
        ticker = identity.upper().split("-")
        if (
            entry.market.source != "kalshi"
            or len(ticker) != 3
            or ticker[0] != ("KXATPCHALLENGERMATCH" if bundled else "KXNBAGAME")
            or not ticker[1]
            or not ticker[2]
        ):
            return False
        if fixture is not None and ticker[1] != fixture:
            return False
        fixture = ticker[1]
        suffixes.add(ticker[2])
        if any(
            _names_a_draw(candidate.name, home_team_name, away_team_name)
            or _names_a_draw(
                candidate.name, contributors[0][2].name, contributors[1][2].name
            )
            for candidate in entry.outcomes
        ):
            return False
        if (
            home_prob == yes_prob
            and _is_unique_named_home_quote(entry, outcome, home_team_name, away_team_name)
        ):
            sides.add("home")
        elif (
            home_prob == 1.0 - yes_prob
            and _is_unique_named_home_quote(entry, outcome, away_team_name, home_team_name)
        ):
            sides.add("away")
        else:
            return False
    return len(suffixes) == 2 and sides == {"home", "away"}


#: ``llm_sport_category`` values of the sports whose game can end in a draw.
_DRAW_SPORT_CATEGORIES = frozenset({"soccer", "cricket"})


def market_prices_a_draw(market: Any) -> bool:
    """Whether this market's own sport can end in a draw (#8814).

    Read off the market row, because that is what every caller of this module
    holds. A row that carries no category answers False: the old behaviour.
    """
    category = getattr(market, "llm_sport_category", None)
    return isinstance(category, str) and category.lower() in _DRAW_SPORT_CATEGORIES


def away_leg_complement_is_not_home(
    outcomes: Sequence[Any],
    outcome: Any,
    yes_is_home: bool,
    home_team_name: str,
    away_team_name: str,
    *,
    prices_a_draw: bool = False,
) -> bool:
    """True when ``1 - P(outcome)`` would be read as home and is NOT home.

    A named away win plus an explicit draw is not a binary complement.
    Draw identity survives a temporarily absent price; lacking a priced
    home leg means no home reading, never P(home) = 1 - P(away).

    Shared by the live reading below and the chart backfill's orientation
    (#9066): the backfill once oriented a 3-way Kalshi field on its England
    leg while Croatia's price was absent, stored ``1 - P(England)`` =
    P(Croatia) + P(Tie) as Croatia's line, and a later run oriented on the
    Croatia leg — the two series interleaved into a 23%<->80% square wave.
    One rule, one copy (#1951).

    Sides are named by the resolver's own test, read through the module so a
    patched resolver patches this guard too. On the linker's narrower rule,
    ``Los Angeles G`` (the LA Galaxy row the resolver selects) named no side
    here, and P(home) + P(Tie) was published as home (#10090).

    ``prices_a_draw`` says the game can end in a draw (#8814). There the draw is
    missing mass even when the market does not list it: a soccer market holding
    only the away team at 27.5% gave the home team 72.5%, the draw counted as a
    home win. So the complement needs an outcome that names the home team; a
    market that lists both teams and no draw is two-way and keeps its reading.
    """
    if yes_is_home:
        return False
    if prices_a_draw and not any(
        candidate.name
        and _pmm._outcome_names_team(candidate.name, home_team_name)
        and not _pmm._outcome_names_team(candidate.name, away_team_name)
        for candidate in outcomes
    ):
        return True
    if not (
        _pmm._outcome_names_team(outcome.name, away_team_name)
        and not _pmm._outcome_names_team(outcome.name, home_team_name)
    ):
        return False
    from app.utils.venue_settlement import _names_a_draw

    return any(
        _names_a_draw(candidate.name, home_team_name, away_team_name)
        for candidate in outcomes
    )


def _home_probability_for_market(
    entry: MarketOutcomes, matchup: Any, home_team_name: str, away_team_name: str
) -> Optional[tuple[float, Any, float]]:
    """This single market's implied home probability, or None if it can't say.

    ``matchup`` is the SPEAKING market's parse, deliberately, and it is passed
    in rather than re-derived per market. Kalshi's per-team pair carries two
    different market names for one game, so re-deriving would let the two halves
    of a devig disagree about which side is home — averaging a home reading with
    an away one, silently, only on the two-market path.
    """
    ordered = sorted(entry.outcomes, key=lambda o: o.rank or 999)
    if not ordered:
        return None

    ml_result = find_moneyline_outcome(
        ordered, matchup, home_team_name, away_team_name,
    )
    if not ml_result:
        return None

    outcome, yes_is_home = ml_result
    if away_leg_complement_is_not_home(
        ordered, outcome, yes_is_home, home_team_name, away_team_name,
        prices_a_draw=market_prices_a_draw(entry.market),
    ):
        return None
    if outcome.current_probability is None:
        return None
    yes_prob = float(outcome.current_probability)
    home_prob = yes_prob if yes_is_home else 1.0 - yes_prob
    return home_prob, outcome, yes_prob


def _class_says_game_winner(market: Any) -> bool:
    """Whether the ONE shared class recognizer calls this market a game winner.

    Polymarket decomposes a game into a dozen rows that share the
    match-winner's exact two-outcome shape and its "A vs. B" title, then append
    a qualifier: `A vs. B - Halftime Result`, `- Exact Score`,
    `: Both Teams to Score`. The matchup parser strips container suffixes to
    recover the participants, so those names PARSE, and their outcomes are the
    two team names, so they RESOLVE. Measured over a 3-day 2,197-group replay:
    an ungated fallback newly stamped 95 such derivatives as the match
    moneyline — a halftime price on the hero, confidently, with nothing on
    screen to say so.

    So a fallback must be a game winner by the ONE shared recognizer
    (`game_market_class`), which is source-agnostic and keys on the bare-matchup
    shape rather than on English words. Its league-tag stripper knows the Kalshi
    spellings, not Polymarket's tournament prefixes (`US Open ATP: A vs B`), so
    the shared parser's own prefix knowledge runs first — re-implementing that
    list here is the #1951 drift failure, where the second copy does not throw
    when it disagrees, it just quietly answers differently.

    THAT FAIL-CLOSED SENTENCE WAS THE BUG (#5660), and it used to read here as
    a reassurance: "a prefix neither module recognizes leaves the colon in
    place, the name is not a bare matchup, and the market stays silent". It was
    an accurate description and a silent one — the Kalshi-spelling stripper
    recognizes none of Polymarket's tournament prefixes, so fixtures titled
    `M25 Sintra: A vs B`, `PPA - Women's Singles: A vs B`, `Fight Night: A vs B`
    stayed silent for their prefix alone while Gamma called them `moneyline`.
    The shared recognizer now reads the matchup behind a competition prefix
    itself, so the fallback no longer depends on this module's stripper knowing
    a venue's tournament vocabulary: **319** markets linked to an event
    commencing within ±7 days newly clear this gate, and **0** stop clearing it
    (measured 2026-09-12).

    NOT 408 — that is the RAW recognizer's delta, and this function does not
    call it raw. `_strip_category_prefix` already knew `US Open ATP`, `Top 14`,
    `United Rugby Championship`, `UFC` and the cricket series, so those 89 were
    never mute here. They were something subtler and worth naming: they SPOKE
    while `content_understanding` stored their `semantic_type` as `other`, the
    writer and the record disagreeing about one row. Event 15310688
    (Zverev vs Shelton) was carrying a verified leg from exactly such a market.

    Still fail-closed where it must be: the recognizer splits at the LAST colon,
    so a qualifier hung off the END is refused exactly as before, and a head
    naming a segment rather than a competition (`Set 1 Winner: …`, `Map 1: …`)
    is refused by name.
    """
    name = market.name or ""
    return classify_game_market_class(
        _strip_category_prefix(name), market.external_id
    ) == "moneyline"


# ── The kickoff grace, DERIVED from the observer's enforced clock (#4854) ────
#
# The obvious predicate — "every price predates kickoff" — is TRUE for a couple
# of minutes at EVERY kickoff, because the last healthy poll landed just before
# the whistle. Retiring on it bare would drop and re-add the leg at the start of
# every game, which is precisely the twitch `count_admissible_speakers`'
# docstring exists to forbid. So the predicate needs a grace, and the grace is
# derived rather than picked.
#
# The live poll is the fastest observer of one of these books, so how long a leg
# the poller is actually reaching can sit unobserved is a property of that task's
# clock. It is sized off the bound that is ENFORCED, never off the cadence or a
# p95: the beat is 120s (`poll-live-prediction-markets`, `schedule: 120.0`) and
# the global `task_time_limit` is 300s — a HARD limit, Celery SIGKILLs the child,
# and `poll_live_prediction_markets` declares no override — so a pass cannot
# outrun it before the next beat starts clean. One beat plus one maximal pass is
# therefore the longest a healthy leg can go unobserved.
#
# The 15-minute matcher is deliberately NOT the basis: it re-derives from rows it
# already holds instead of re-observing, so its cadence says nothing about when
# we last heard from the venue.
_LIVE_POLL_BEAT_SECONDS = 120
_LIVE_POLL_ENFORCED_HARD_KILL_SECONDS = 300
UNOBSERVED_SINCE_KICKOFF_GRACE = timedelta(
    seconds=_LIVE_POLL_BEAT_SECONDS + _LIVE_POLL_ENFORCED_HARD_KILL_SECONDS
)

# ── And the window CLOSES, because a stale leg stops being this defect ───────
#
# The window is two-sided for a reason that is this issue's own scope boundary
# rather than a convenience. latency/346 sized the class on live pages and split
# it explicitly: of the marked rows, the ones **over 24h old all carry a
# settlement flag** and are #4024's wrong-fixture attachment, a different defect
# with a different fix; the band that belongs here is the two-to-six-hour one on
# a game actually in progress. An event still marked `live` half a day after its
# kickoff is not a long match, it is a status or attachment defect, and silently
# retiring its leg would hide that rather than fix it.
#
# It costs this ship nothing, which is the test of an honest bound: measured on
# production 2026-09-12 17:3xZ, every frozen Polymarket leg on a `status='live'`
# event is under **3.4 hours** past kickoff — the whole population sits in the
# first quarter of the window.
#
# It also keeps the gate off rows whose clock cannot be trusted at all. This is
# the only clause here that reads the wall clock, and gotcha #44's lesson is that
# a fixed-date fixture replayed months later drifts arbitrarily far from its own
# anchor; outside this window the gate abstains rather than acting on a date it
# has no business trusting.
UNOBSERVED_SINCE_KICKOFF_WINDOW_CLOSES = timedelta(hours=12)


def _as_utc(value: Any) -> Optional[datetime]:
    """A timezone-aware UTC datetime, or None if it is not one at all.

    Naive stamps are read as UTC because that is what every writer on this path
    stores. Anything that is not a datetime — a test double's string, a None —
    is "no evidence" and the caller abstains rather than guessing.
    """
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _last_observation(outcomes: Optional[Sequence[Any]]) -> Optional[datetime]:
    """When we last OBSERVED this book, or None if we cannot tell.

    `futures_outcomes.last_updated` is the right stamp and the price itself is
    the wrong one. The pollers write `last_updated` unconditionally on every
    successful read, so it records that we HEARD from the venue, not that the
    number moved — which is exactly the question here. A price that has not
    changed in an hour on a quiet book is fine; a price nobody has looked at
    since before kickoff is not.

    The NEWEST stamp in the book wins: one outcome lagging is not evidence the
    book is unobserved, and taking the oldest would fire on a half-written one.
    """
    newest: Optional[datetime] = None
    for outcome in outcomes or ():
        stamp = _as_utc(getattr(outcome, "last_updated", None))
        if stamp is not None and (newest is None or stamp > newest):
            newest = stamp
    return newest


def _bundled_pair_observed_since_start(entry: MarketOutcomes) -> bool:
    """Each new contributor must have its own observation, after kickoff
    when kickoff has passed. Do not borrow the newest sibling's clock.
    """
    clocks = [_as_utc(getattr(row, "last_updated", None)) for row in entry.outcomes]
    if not clocks or any(stamp is None for stamp in clocks):
        return False
    start = _as_utc(getattr(entry, "event_commence_time", None))
    if start is not None and start <= datetime.now(timezone.utc):
        return all(stamp >= start for stamp in clocks)
    return True


def speaker_unobserved_since_kickoff(
    market: Any,
    outcomes: Optional[Sequence[Any]],
    event_commence_time: Optional[datetime],
    now: Optional[datetime] = None,
) -> bool:
    """Whether this market's book has not been observed since the game started.

    THE THIRD WAY A SOURCE FALLS SILENT (#4854), and the one the other two
    cannot see. `count_admissible_speakers` catches a group holding nothing but
    Player Props; `admissible_speakers_are_all_settled` catches a winner market
    that has stopped being able to answer. Neither catches the case where the
    winner market is right there, admissible, and PRICED — with a price from
    before the whistle. That book resolves a side perfectly well, so the reading
    is not None, the retirement path is never reached, and a pre-kickoff number
    goes on deciding a live match's published probability.

    Measured on production 2026-09-12 17:0xZ, `status='live'` events: of 323
    Polymarket legs, **134 carry no observation since their event's kickoff**,
    and all 134 are past the grace below. A further 8 legs sat 6 minutes past
    kickoff — inside the grace, protected, and the reason the grace exists.

    DECAY IS NOT ENOUGH, which is why this retires rather than demotes. Making
    the stamp honest lets `_relative_staleness_multiplier` demote the leg, and a
    demoted leg is still a leg: a weighted median is decided by POSITION, not by
    weight, so a 10%-weight source still chooses the published number when it
    sits in the middle. Only removing it removes it.

    Three abstentions, all "no evidence" rather than "fresh":

      * no ``event_commence_time`` — the caller does not know when the game
        started, so it cannot know whether we have heard since;
      * no readable ``last_updated`` on any outcome — an unfetched book, which
        is the transient case this must not touch;
      * the game has not been underway longer than the grace — see
        ``UNOBSERVED_SINCE_KICKOFF_GRACE`` for why that window is 7 minutes and
        why it is derived from the poll's enforced hard kill rather than chosen;
      * the game has been "underway" for longer than
        ``UNOBSERVED_SINCE_KICKOFF_WINDOW_CLOSES``, which is not a long match but
        a status or attachment defect — #4024's class, which latency/346
        measured and excluded from this one.
    """
    kickoff = _as_utc(event_commence_time)
    if kickoff is None:
        return False
    moment = _as_utc(now) or datetime.now(timezone.utc)
    underway_for = moment - kickoff
    if not (
        UNOBSERVED_SINCE_KICKOFF_GRACE
        < underway_for
        < UNOBSERVED_SINCE_KICKOFF_WINDOW_CLOSES
    ):
        return False
    observed = _last_observation(outcomes)
    if observed is None:
        return False
    return observed < kickoff


def admissible_as_blend_speaker(
    market: Any,
    *,
    is_primary: bool,
    outcomes: Optional[Sequence[Any]] = None,
    event_commence_time: Optional[datetime] = None,
    event_has_result: Optional[bool] = None,
    now: Optional[datetime] = None,
) -> bool:
    """Whether this market may speak for its source — primary or not (#5031).

    THE PRIMARY USED TO BE EXEMPT, and that exemption was the bug. The reasoning
    for it was that the primary is "the row the live writers have always
    trusted", so gating it would retire readings that ship today. True for
    Kalshi. False for Polymarket, because for Polymarket the primary is not a
    trusted row at all: `is_game_winner_market` is hard-False for every
    non-Kalshi source, so `select_primary_market`'s tie-break degrades to
    "lowest market id" — the OLDEST row — and Polymarket mints Exact Score,
    Total Corners and Player Props before the match-winner child. The row that
    inherited the primary's exemption was therefore, routinely, a derivative.

    It did not merely fail to speak. Those derivatives' outcomes are named after
    the teams (`St. Louis City SC 2 - 2 Minnesota United FC`,
    `Columbus Crew`, `Venezia FC (-1.5)`), so `find_moneyline_outcome` resolves
    them by containment and the price of an exact scoreline is written as the
    match winner. Measured over every OPEN Polymarket market linked to an event
    commencing in (-6h, +48h) — 1,096 markets / 231 groups, 2026-09-11 04:20Z:
    89 groups have a non-winner primary, and in **10 of them the derivative is
    resolving and its number is the one stored on the event right now** (event
    15301219 holds **0.070** from an Exact Score `2 - 2` leg against Kalshi's
    0.705; event 15297961 holds 0.13 off a `(-1.5)` spread outcome).

    THE GATE IS PER SOURCE, AND MEASURING THAT WAS THE WHOLE JOB. Applying the
    class recognizer to the primary of EVERY source reads as the simpler rule
    and is a regression: over the same window's 468 Kalshi groups it refuses 13
    live UFC primaries — `Fight Night: Silva vs Delgado`, ticker
    `KXUFCFIGHT-26SEP12SILDEL` — because the colon makes the title not a bare
    matchup, no winner word appears, and the ticker carries neither "game" nor
    "winner". Every one is the real fight winner, every one holds a stored leg,
    and none has another winner market to fall back to, so the whole card would
    have gone blank. So:

      * **Kalshi** already has a venue-side admission rule that is measured and
        enforced on primary and fallback alike — `feeds_win_prob_blend` on the
        ticker, applied in `_reading_for_entry`. Nothing here changes for it;
        the class recognizer is simply the wrong instrument on a Kalshi row.
      * **Every other source** has no such signal — that absence *is* the defect
        — so the class recognizer decides, for the primary exactly as for a
        fallback.

    The fallback keeps its existing burden unchanged, including on Kalshi, where
    it is stricter than the primary's. That asymmetry is the pre-existing #759
    design ("new admission proves itself") and this is not the queue that moves
    it.

    ── ``outcomes``: the row's own refutation (#5273) ───────────────────────

    The name recognizer above reads a TITLE, and Polymarket's event-level
    container wears the match's title while carrying the derivative books as
    its outcomes (`Duquesne | Spread -16.5`). So the class gate admits it and
    `find_moneyline_outcome` resolves the lone competitor-shaped outcome,
    publishing a handicap's price as the winner. Passing the outcomes lets the
    market refute itself — see `outcomes_refute_game_winner` for the measured
    population and for why one derivative outcome is the whole signal.

    IT IS ASKED EXACTLY WHERE THE CLASS RECOGNIZER IS ASKED, never of a Kalshi
    primary. Not because the outcome test would misfire there — Kalshi's pair
    is `Yes | No` and would pass — but because the Kalshi primary's exemption
    is a MEASURED one (the 13 UFC fights above) and widening a second
    instrument onto it would change a population this queue did not measure.
    The Kalshi delta is therefore provably zero.

    ``outcomes`` defaults to None, which is "no evidence" and refuses nothing,
    so a caller that has not loaded them — `event_chart_backfill` — keeps the
    behaviour it has today rather than silently acquiring a new gate.

    ── ``event_commence_time``: has anyone looked since kickoff? (#4854) ─────

    A market can be the right KIND of question, carry outcomes that refute
    nothing, and still be quoting a price from before the whistle. That is
    `speaker_unobserved_since_kickoff`, and it is asked here — rather than in
    the retirement path beside the other two silences — because the retirement
    path is only reached when the reading is None, and this book's whole problem
    is that it resolves perfectly well. Gating admission is what makes the
    reading None, and the existing `count_admissible_speakers == 0` retirement
    then clears the stored leg with no new wiring at all.

    NOT ASKED OF KALSHI, and the delta there is provably zero. The class is
    Polymarket's: on `status='live'` events 134 of 323 Polymarket legs carry no
    post-kickoff observation, and latency/346 measured 55.7% of Polymarket legs
    over 30 minutes old against Kalshi's 4.6%. Kalshi's primary returns True
    above before any clause runs, so a Kalshi group always keeps a speaker and
    could never be retired by this anyway — asking it of Kalshi's FALLBACKS
    would only change which Kalshi row speaks, in a population this queue did
    not measure, for no ship. Same reasoning the outcomes test is held off the
    Kalshi primary above.
    """
    # ── A SETTLED MARKET MAY NOT SPEAK FOR A GAME WE HAVE NO RESULT FOR (#5820)
    #
    # ABOVE THE KALSHI PRIMARY'S EXEMPTION, deliberately, and that placement is
    # the fix rather than an ordering detail. The exemption below says "the
    # class recognizer is the wrong instrument on a Kalshi row" — a statement
    # about a market's KIND. This clause is not about kind: it is the row
    # refuting itself, and a Kalshi primary is the specimen. Event 15310861
    # (Liu vs Blinkova) published **0.99** stamped `updated_at 03:53:13Z` from
    # market 60836384, which Kalshi had settled at **00:40:00Z** — three hours
    # and thirteen minutes earlier — over a page reading "No result reported".
    # Put this clause after the exemption and that specimen still speaks.
    #
    # #5548'S ARM CANNOT REACH IT, and that is why a second clause exists rather
    # than a wider `_is_settled_book`. That arm is a PRICE mechanism: every
    # outcome at 0.00/1.00, so `find_moneyline_outcome` can never resolve a side
    # and the group falls silent on its own. A Kalshi book settles at the last
    # TRADE — 0.99/0.01 — which is strictly inside the band, so the reading is
    # not None, `_retire_unbacked_blend_source` is never called, and the writer
    # publishes a settlement price as a live observation every fifteen minutes.
    # Measured over the 7-day linked window (2026-09-13 05:2xZ): of 936 events
    # holding a Kalshi leg, 151 cite a market their own row says is settled
    # while carrying no result — 106 of them at a non-terminal price, invisible
    # to the price arm. Polymarket adds 23 more.
    #
    # THE SCOPE IS `completed_at IS NULL` AND THE OTHER DIRECTION IS LOAD-BEARING
    # (gotcha #43). On an event we HAVE completed, the settlement price is the
    # truth and "settled means settled" — 221 events in the same window hold
    # exactly that leg and none of them may lose it, which is why this asks
    # `event_has_result is False` and not `not event_has_result`. A caller that
    # never measured it passes None and nothing changes for it.
    #
    # `market_assigned_settled` is `app/utils/settledness.py`'s predicate, not a
    # second copy of it (#1951): it reads the row's own status AND its grade, so
    # it also covers gotcha #33's settled-but-`status='open'` Kalshi rows, which
    # a status test written here would have missed.
    #
    # THE OUTCOME LIST IS PASSED EXPLICITLY, ALWAYS, even when it is empty. That
    # helper falls back to `market.outcomes` when handed None, and both live
    # callers hold async ORM rows whose `outcomes` is a lazy relationship —
    # touching it here would raise MissingGreenlet inside a pure function on the
    # write path. An unsupplied list therefore abstains from the grade arm and
    # leaves the status arm to decide, which is the same conservative direction
    # `_is_settled_book` takes on a book it has not fetched.
    if event_has_result is False and market_assigned_settled(
        market, list(outcomes or [])
    ):
        return False
    if getattr(market, "source", None) == "kalshi" and is_primary:
        return True
    if not _class_says_game_winner(market):
        return False
    # #9348: the title recognizer admits `…: Completed Match: A vs B` (it reads
    # the novelty as a competition prefix), and its generic "Yes" then orients
    # onto the first-named player. The venue's own label says otherwise. Only a
    # PRESENT label refutes; Kalshi rows carry none, so the Kalshi delta is zero.
    if venue_label_refutes_full_contest_winner(market):
        return False
    if outcomes_refute_game_winner(
        [getattr(o, "name", None) for o in outcomes] if outcomes else None
    ):
        return False
    if getattr(market, "source", None) != "kalshi" and speaker_unobserved_since_kickoff(
        market, outcomes, event_commence_time, now
    ):
        return False
    return True


def count_admissible_speakers(group: Sequence[MarketOutcomes]) -> int:
    """How many markets in this group are ALLOWED to speak for the source.

    The discriminator behind a stored reading's retirement (#5031), and it has
    to be a different question from "did the group speak", because those two
    fail for opposite reasons and only one of them may retire a number:

      * **zero admissible markets** is STRUCTURAL. The source has linked this
        event nothing but Player Props and Total Corners; it holds no opinion
        about who wins and it will not grow one on the next pass. A stored leg
        here is the #1163 phantom in a second costume — a blend input with no
        backing market — and it must go.
      * **admissible markets that cannot resolve right now** is TRANSIENT: an
        untraded winner market with a null price, an outcome list not yet
        fetched. Retiring on that would drop and re-add the leg as prices come
        and go, and the hero would twitch by a source's whole weight every
        fifteen minutes.

    So a caller retires on this returning 0, never on a `None` reading alone.
    Asked with the same per-source rule the reading itself uses, so a Kalshi
    group can never be retired by it (its primary is always admissible here,
    and its props are refused far upstream by `feeds_win_prob_blend`).
    """
    return len(admissible_speakers(group))


def admissible_speakers(
    group: Sequence[MarketOutcomes],
    *,
    now: Optional[datetime] = None,
    apply_observation_gate: bool = True,
) -> list[MarketOutcomes]:
    """The entries in this group ALLOWED to speak for the source.

    ``apply_observation_gate=False`` withholds the kickoff from the admission
    call, which makes #4854's observation clause abstain by construction. It is
    how `admissible_speakers_are_unobserved_since_kickoff` asks "would anything
    have spoken but for that clause" without writing a second admission rule —
    see that function. Nothing on the writing path passes it.

    Factored out so `count_admissible_speakers` and
    `admissible_speakers_are_all_settled` cannot drift into two opinions of
    which rows are admissible: they are the same question asked twice, and a
    second copy of an admission rule is the #1951 failure ("the second copy
    does not throw when it disagrees, it just quietly answers differently").
    The primary is selected here, once, because admissibility is per-source AND
    per-role — `admissible_as_blend_speaker` exempts a Kalshi PRIMARY only.
    """
    entries = list(group or [])
    if not entries:
        return []
    primary = select_primary_market(entries)
    primary_id = primary.market.id if primary is not None else None
    return [
        entry
        for entry in entries
        if admissible_as_blend_speaker(
            entry.market,
            is_primary=entry.market.id == primary_id,
            outcomes=entry.outcomes,
            event_commence_time=(
                getattr(entry, "event_commence_time", None)
                if apply_observation_gate
                else None
            ),
            # NOT withheld by ``apply_observation_gate`` — that switch exists to
            # abstain #4854's clause alone, so the "would anything have spoken
            # but for the kickoff" question keeps every other rule intact. A
            # settled market is not unobserved-since-kickoff and must not be
            # counted as one.
            event_has_result=getattr(entry, "event_has_result", None),
            now=now,
        )
    ]


def admissible_speakers_are_unobserved_since_kickoff(
    group: Sequence[MarketOutcomes], now: Optional[datetime] = None
) -> bool:
    """Whether the observation gate is what silenced this whole group (#4854).

    Purely a question about WHICH CAUSE, asked so the funnel can say it. Once
    `speaker_unobserved_since_kickoff` is part of admission, a group frozen since
    before kickoff arrives at the retirement with zero admissible speakers and is
    indistinguishable there from #5031's group-of-Player-Props. Folding a new
    cause into an old counter makes it look like a spike in the old one, and the
    two need separate reach measurements.

    Asked by running the SAME admission function twice — once with the kickoff
    and once without — rather than by re-deriving which rows are stale beside it.
    Withholding ``event_commence_time`` makes the observation clause abstain by
    construction, so the second call is this module's own rule minus exactly one
    clause, never a second copy of it (the #1951 drift failure).

    Returns False when the group has no speaker even with the gate off: that is
    the structural-silence case and `count_admissible_speakers` already owns it.
    """
    without_gate = admissible_speakers(group, apply_observation_gate=False)
    if not without_gate:
        return False
    return not admissible_speakers(group, now=now)


def admissible_speakers_are_settled_without_result(
    group: Sequence[MarketOutcomes],
) -> bool:
    """Whether the settled-speaker clause is what silenced this group (#5820).

    A question about WHICH CAUSE, asked so the funnel can say it, and built the
    same way `admissible_speakers_are_unobserved_since_kickoff` is: run the SAME
    admission function twice, once with the clause armed and once with it
    abstaining, rather than re-deriving beside it which rows are settled. The
    second call withholds `event_has_result` — the tri-state's None is exactly
    "do not arm this clause" — so it is this module's own rule minus one clause
    and never a second copy of it (#1951).

    Without this the group arrives at the retirement with zero admissible
    speakers and is indistinguishable there from #5031's group-of-Player-Props
    and #4854's frozen book. Folding a new cause into an old counter makes it
    read as a spike in the old one, and the three need separate reach
    measurements.

    Returns False when the group has no speaker even with the clause abstaining:
    that is the structural case `count_admissible_speakers` already owns.
    """
    entries = list(group or [])
    if not entries:
        return False
    without_clause = [
        MarketOutcomes(
            market=entry.market,
            outcomes=entry.outcomes,
            event_commence_time=entry.event_commence_time,
            event_has_result=None,
        )
        for entry in entries
    ]
    if not admissible_speakers(without_clause):
        return False
    return not admissible_speakers(entries)


def _is_settled_book(entry: MarketOutcomes) -> bool:
    """Whether this market's book is SETTLED — every outcome at a terminal price.

    The mechanism, not a proxy for it. All three resolution paths in
    `find_moneyline_outcome` — the team-match loop, the full-matchup fallback
    and the generic Yes/No last resort — skip any outcome that is not strictly
    between 0 and 1. So a book whose every priced outcome sits AT a boundary
    cannot produce a reading by any route, and never will again: a settled price
    does not come back off 0.00/1.00. That is what makes this permanent rather
    than transient, which is the whole distinction `count_admissible_speakers`
    exists to protect (see its docstring).

    Deliberately conservative in both of the ways it can abstain, because the
    cost of a false positive is retiring a live source leg:

      * an EMPTY outcome list is not settled — it is a book we have not fetched
        yet, which is the transient case;
      * an outcome with NO price is not settled — same reason. Every outcome
        must be priced and terminal, so a half-written book abstains.

    Mirrors `find_moneyline_outcome`'s own `prob <= 0 or prob >= 1` test rather
    than re-deriving a threshold beside it.
    """
    outcomes = list(entry.outcomes or [])
    if not outcomes:
        return False
    for outcome in outcomes:
        raw = getattr(outcome, "current_probability", None)
        if raw is None:
            return False
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return False
        if 0.0 < value < 1.0:
            return False
    return True


def admissible_speakers_are_all_settled(group: Sequence[MarketOutcomes]) -> bool:
    """Whether every market admitted to speak here is a SETTLED book (#5548).

    The second way a source can fall permanently silent, and it is invisible to
    `count_admissible_speakers`. A settled Polymarket container collapses to its
    winning outcome alone — `[('San Diego Padres', 1.0)]` — which is a bare
    matchup by title carrying no derivative vocabulary, so it stays ADMISSIBLE
    while being unable to resolve a side. Retirement asks "can anything speak?"
    and gets yes; the writer asks "did anything speak?" and gets no; the stored
    pre-settlement price is then frozen on the page forever. Event 15309667
    published 0.069 for the Giants hours after Polymarket settled the game to
    the Padres.

    Returns False when the group has NO admissible speaker, deliberately: that
    is the zero-speaker case and `count_admissible_speakers` already owns it.
    This predicate only ever speaks about a group that HAS speakers, so the two
    retirement causes stay separable in the funnel.
    """
    admissible = admissible_speakers(group)
    if not admissible:
        return False
    return all(_is_settled_book(entry) for entry in admissible)


#: A price no gate in `find_moneyline_outcome` can refuse — see
#: :func:`admissible_speakers_can_never_price_a_side`. Strictly inside the
#: `prob <= 0 or prob >= 1` band every one of that function's three resolution
#: paths enforces, so substituting it removes the PRICE from the question and
#: leaves only the NAMES.
_MID_PRICE = 0.5


@dataclass(frozen=True)
class _MidPricedOutcome:
    """One outcome with its name kept and its price replaced by `_MID_PRICE`.

    A shim, not a row: it exposes exactly the three attributes
    `find_moneyline_outcome` reads (`name`, `current_probability`, `rank`) and
    is never written anywhere. The real outcome is left untouched — this module
    is the pure half and does no I/O (see the module docstring).
    """

    name: Optional[str]
    current_probability: float
    rank: Optional[int]


def _mid_priced(entry: MarketOutcomes) -> MarketOutcomes:
    """`entry` with every outcome repriced to `_MID_PRICE`, names unchanged."""
    return MarketOutcomes(
        market=entry.market,
        outcomes=[
            _MidPricedOutcome(
                name=getattr(outcome, "name", None),
                current_probability=_MID_PRICE,
                rank=getattr(outcome, "rank", None),
            )
            for outcome in entry.outcomes
        ],
        event_commence_time=entry.event_commence_time,
        event_has_result=entry.event_has_result,
    )


def admissible_speakers_can_never_price_a_side(
    group: Sequence[MarketOutcomes], home_team_name: str, away_team_name: str
) -> bool:
    """Whether this group's speakers are silenced by their OUTCOME NAMES (#6642).

    THE FOURTH WAY A SOURCE FALLS PERMANENTLY SILENT, and the three before it
    are all price- or status-shaped, so none can see it. Polymarket links a
    soccer fixture a container titled with the bare matchup — admissible, by
    every rule this module has — whose only outcome is
    `Draw (DPR Korea vs. Japan)`. #6604 taught `find_moneyline_outcome` to
    refuse that name (it is a different question from "who won"), so the reading
    went to None and the writer correctly stopped writing. Nothing retired the
    number already stored: `count_admissible_speakers` counts 1, the book is not
    settled, it was observed this hour. `/events/15312330` therefore went on
    printing **26 %** for DPR Korea — the draw's price wearing Korea's name —
    with an hour-by-hour chart drawn from it, indefinitely.

    THE PRICE IS TAKEN OUT OF THE QUESTION, WHICH IS WHAT MAKES THIS PERMANENT
    RATHER THAN TRANSIENT — the distinction `count_admissible_speakers` exists
    to protect (see its docstring; retiring on a transient silence twitches the
    hero by a whole source weight every fifteen minutes). Every resolution path
    in `find_moneyline_outcome` needs two things of an outcome: a price strictly
    inside (0, 1), and a NAME that clears one of its three name tests. So each
    admissible speaker is asked again with every price held at `_MID_PRICE` — a
    value no price gate can refuse. If the real resolver STILL says nothing,
    then no price this book can ever quote will make it speak, because the only
    thing left deciding is the names, and an outcome does not get renamed into a
    team. `_is_settled_book` is the same argument from the other side: it holds
    the names and reads the prices.

    ASKED THROUGH THE REAL RESOLVER, never beside it. The predicate is
    `_reading_for_entry` — this module's own admission-plus-resolution rule —
    run over a repriced copy, so it cannot drift into a second opinion of what
    resolves (#1951). The copy is a shim; nothing is written back.

    IT CAN ONLY EVER REFUSE MORE THAN "THE READING IS NONE", never less: a
    mid-price makes resolution strictly easier, so every group this returns True
    for is already silent today. The caller reaches it only on a None reading
    anyway, and that ordering is belt-and-braces rather than the argument.

    FOUR ABSTENTIONS, each because the cost of a false positive is retiring a
    live source leg:

      * NO ADMISSIBLE SPEAKER — the zero-speaker case, #5031's, and returning
        False here keeps the two causes separable in the funnel exactly as
        `admissible_speakers_are_all_settled` does;
      * an EMPTY outcome list on any speaker — a book we have not fetched is the
        transient case, the same abstention `_is_settled_book` makes;
      * a speaker whose title does not PARSE into a matchup — that book is mute
        for a reason that lives in the parser, not in its outcome names, and
        folding it in here would hide a parser defect behind a retirement
        counter. Measured 0 of 45 in the population below;
      * a Kalshi speaker its own VENUE-SIDE gate refuses. `feeds_win_prob_blend`
        reads the ticker, not the outcome names, so a group silenced by it is
        silenced for a reason this predicate is not entitled to speak about —
        and that refusal is a vocabulary, so a ticker prefix nobody has taught
        it yet would read here as "the names can never price" and retire a live
        Kalshi hero. Its own guard test below caught exactly that. Kalshi is
        never retired by any arm in this module today (its primary is always
        admissible), and this keeps it that way;
      * anything the real resolver can still price at a mid price.

    MEASURED, production 2026-09-17 00:5xZ, over every `scheduled`/`live` event
    carrying a stored Polymarket leg and a bare-matchup-shaped linked market
    (553 events): **45 are silent today, all 45 for this one cause**, and 508
    speak normally and are untouched. 41 of the 45 store a draw leg's price
    outright and 4 store its complement. **The Kalshi delta is measured, not
    asserted: 0.** Over the same window's 312 events holding a stored Kalshi
    leg, none is silent today and none would be retired by this arm — Kalshi's
    admission is venue-side (`feeds_win_prob_blend`) and its props never reach a
    blend — so the rule is left source-agnostic rather than carrying a special
    case that no population exercises.
    """
    admissible = admissible_speakers(group)
    if not admissible:
        return False
    for entry in admissible:
        if not entry.outcomes:
            return False
        if entry.market.source == "kalshi" and not feeds_win_prob_blend(
            entry.market.external_id or ""
        ):
            return False
        if _matchup_for_entry(entry) is None:
            return False
        if _reading_for_entry(
            _mid_priced(entry), home_team_name, away_team_name
        ) is not None:
            return False
    return True


def _matchup_for_entry(entry: MarketOutcomes) -> Any:
    """This market's parsed matchup, or None — the ONE expression that builds it.

    Extracted so `_reading_for_entry` and
    `admissible_speakers_can_never_price_a_side` cannot come to differ about
    which title is parsed. Narrowing the name to the competition tail first is
    load-bearing, not cosmetic (CERT-2751) — see the caller's own comment.
    """
    return extract_matchup_with_ticker_fallback(
        competition_prefix_tail(entry.market.name) or entry.market.name,
        external_id=entry.market.external_id,
    )


def _reading_for_entry(
    entry: MarketOutcomes, home_team_name: str, away_team_name: str
) -> Optional[tuple[Any, float, Any, float, Optional[float], Optional[float]]]:
    """``(matchup, home prob, outcome, yes prob, away prob, draw prob)``, or None.

    The last two are the OTHER MEMBERS of a three-way game (#6277) and are
    ``None`` on every two-way market — see :func:`find_three_way_partition`,
    which decides it, and ``BlendReading.away_probability``, which carries it.

    The whole admission rule for a single market lives here — the Kalshi
    props/spreads gate, the name parse, and the moneyline resolution — so that
    trying a second market widens the SEARCH without widening what is allowed
    to speak. A market that cannot clear every one of these still says nothing.
    """
    # Kalshi props/spreads never write the blend, whatever they are linked to.
    if entry.market.source == "kalshi" and entry.market.external_id:
        if not feeds_win_prob_blend(entry.market.external_id):
            return None

    # Uses the ticker fallback for generically-named Kalshi markets.
    #
    # THE NAME IS NARROWED TO THE MATCHUP FIRST, BY THE SAME FUNCTION THAT
    # RECOGNIZED IT (CERT-2751). Teaching `_class_says_game_winner` to read a
    # competition prefix was not enough to let one speak: the writer parses the
    # title a SECOND time here, and this parser read
    # `PPA - Women's Singles: Hannah Blatt vs Polina Libo` as `PPA` vs
    # `Women's Singles`, format `game_prop`, so the market cleared admission and
    # then produced no reading at all. A classification the writer cannot act on
    # is not a ship.
    #
    # `competition_prefix_tail` returns None for every shape the recognizer
    # refuses — a trailing qualifier, a segment head, a dash-without-colon — so
    # `or entry.market.name` is the identity except where the narrowing is
    # measured, and no derivative is widened by it.
    #
    # MEASURED over the same ±7d linked window (1,752 names, 2026-09-12): of the
    # 408 titles carrying a safe tail, 281 go from UNPARSEABLE to parsed, 11 are
    # CORRECTED (`PPA`/`Women's Singles` -> the two players; `T20 Series
    # Zimbabwe`/`South Africa, Women` -> `Zimbabwe`/`South Africa`), and **0**
    # stop parsing. The remaining 116 already parsed identically.
    #
    # THE EXPRESSION ITSELF LIVES IN `_matchup_for_entry` (#6642), because a
    # second caller now needs the same parse and two copies of it would be free
    # to disagree about which title is read — the #1951 drift this module exists
    # to prevent. Nothing about the parse changed when it moved.
    matchup = _matchup_for_entry(entry)
    if not matchup:
        return None

    reading = _home_probability_for_market(
        entry, matchup, home_team_name, away_team_name,
    )
    if reading is None:
        return None

    home_prob, outcome, yes_prob = reading

    # #6277 — the second slot is a READING now, wherever the venue priced one.
    # Asked of the SPEAKING market only and anchored on the row that produced
    # `home_prob`, so a partition can never be paired with a home number that
    # came from somewhere else in the group.
    away_prob = draw_prob = None
    partition = find_three_way_partition(
        list(entry.outcomes or []), outcome, home_team_name, away_team_name,
    )
    if partition is not None:
        away_outcome, draw_outcome = partition
        away_prob = float(away_outcome.current_probability)
        draw_prob = float(draw_outcome.current_probability)

    return matchup, home_prob, outcome, yes_prob, away_prob, draw_prob


def _without_duplicated_pm_wrappers(
    entries: list[MarketOutcomes], home_team_name: str, away_team_name: str
) -> list[MarketOutcomes]:
    """Prefer an admissible named duel to its singleton event-container copy.

    PM ingest stores the condition id on the parent outcome as well as the
    child's market. Those exact identities prove one contract, not two prices
    to devig. Titles/group membership alone cannot prove duplication. Keep
    multi-outcome parents (including three-way fields) and unknown identities.
    This lives in the shared resolver so DNPL and durable writers agree.
    """
    def wrapper_condition(entry: MarketOutcomes) -> Optional[str]:
        external_id = getattr(entry.market, "external_id", None)
        if (entry.market.source != "polymarket" or not isinstance(external_id, str)
                or not external_id.isdecimal() or len(entry.outcomes) != 1):
            return None
        condition = getattr(entry.outcomes[0], "external_id", None)
        return condition.lower() if isinstance(condition, str) else None

    wrapper_conditions = {wrapper_condition(entry) for entry in entries} - {None}
    if not wrapper_conditions:
        return entries

    direct_conditions: set[str] = set()
    for entry in entries:
        market = entry.market
        condition = getattr(market, "external_id", None)
        if (market.source != "polymarket" or not isinstance(condition, str)
                or len(condition) != 66 or not condition.startswith("0x")
                or any(c not in "0123456789abcdefABCDEF" for c in condition[2:])
                or len(entry.outcomes) != 2 or condition.lower() not in wrapper_conditions):
            continue
        if not admissible_as_blend_speaker(
            market, is_primary=False, outcomes=entry.outcomes,
            event_commence_time=getattr(entry, "event_commence_time", None),
            event_has_result=getattr(entry, "event_has_result", None),
        ):
            continue
        found = _reading_for_entry(entry, home_team_name, away_team_name)
        if found is None:
            continue
        _matchup, home_prob, outcome, yes_prob, _away, _draw = found
        if (home_prob != yes_prob or not _is_unique_named_home_quote(
                entry, outcome, home_team_name, away_team_name)):
            continue
        if not any(row is not outcome and _is_unique_named_home_quote(
                entry, row, away_team_name, home_team_name) for row in entry.outcomes):
            continue
        direct_conditions.add(condition.lower())

    return [entry for entry in entries if wrapper_condition(entry) not in direct_conditions]


def compute_source_home_probability(
    group: Sequence[MarketOutcomes],
    home_team_name: str,
    away_team_name: str,
    *,
    current_book_midpoint=None,
    current_book_primary_price=None,
    current_primary_input=None,
    require_current_book_midpoint: bool = False,
    current_book_refused=None,
) -> Optional[BlendReading]:
    """The home win probability this source asserts, or None if it asserts none.

    ``group`` is every linked market of ONE source for ONE event, each with its
    outcomes. Returns None — never a guess — whenever the market is not a game
    winner, the matchup cannot be parsed, or no moneyline outcome is found.

    THE PRIMARY IS A PREFERENCE, NOT A VERDICT, AND NOT A LICENCE (#5031). It is
    still asked FIRST, so a group whose primary can legitimately speak keeps
    saying exactly what it said. What it no longer gets is an exemption from
    admission: outside Kalshi the primary must clear the same game-winner
    recognizer a fallback clears, because outside Kalshi "primary" means nothing
    more than "oldest row" (see ``admissible_as_blend_speaker`` for the per-source
    split and the 13 UFC fights that prove it cannot be source-agnostic). Its
    tie-break among equals is "lowest market id", and
    ``is_game_winner_market`` gates only KALSHI — for Polymarket every row of a
    group scores the same, so "lowest id" means OLDEST. Polymarket mints an
    event-level parent and the derivative books (Exact Score, Match O/U) before
    the match-winner child that actually carries the moneyline, so the oldest
    row is routinely one that cannot resolve a side, and the whole source went
    silently blank on the very events this blend exists for. Measured by
    CERT-759: an empty parent at id 1 beside a match-winner child at id 9
    selects primary 1 and reads None.

    So the rest of the group is tried, in the same deterministic id order, and
    the first ADMISSIBLE market that can speak wins.

    Admission is `admissible_as_blend_speaker`, asked of every candidate now,
    the primary included. The Kalshi gate, the name parse and the moneyline
    resolution live in the per-market attempt (`_reading_for_entry`), so a
    Kalshi prop is still refused rather than fallen back onto.

    A GROUP CAN NOW GO SILENT THAT USED TO SPEAK, and that is the point rather
    than a cost: measured over the (-6h,+48h) production window, 10 Polymarket
    groups were resolving an exact scoreline or a corners line as the match
    winner, 6 of them re-point to a real winner market in the same group and 4
    have no winner market at all and correctly say nothing. A caller that stored
    a number from the silenced row must therefore RETIRE it — a gate that only
    refuses to write freezes the old value on the page forever. That duty is the
    caller's because this half is pure; `_phase2_persist_group_reading` carries
    it, under the #1163 source-implies-a-backing-market invariant.

    ``select_primary_market`` itself is deliberately NOT changed: it is also the
    row-picker in the poll's grouping pass, and moving the tie-break under it
    would move a second caller this queue did not measure.

    DEVIG. When the source published exactly two markets for the game (Kalshi's
    per-team pair), both sides are resolved and averaged, which cancels the vig
    the two YES prices carry in opposite directions. With one market, or when
    the sibling cannot be resolved, the single reading stands as-is: an average
    of one usable number and one absent one is not a devig, it is a coin flip
    wearing the word.

    THE SECOND SLOT IS A READING WHERE THE VENUE PRICED ONE (#6277). When the
    speaker prices a coherent three-way partition, ``away_probability`` and
    ``draw_probability`` carry the venue's own numbers for the other two members;
    otherwise both are None and the caller complements, exactly as before. This
    function is the only place that can supply them — a writer holding a bare
    home probability has no route back to the row it came from — which is why a
    defect seen at three call sites is fixed here instead. See ``BlendReading``
    for the invariant and the measurement.
    """
    entries = _without_duplicated_pm_wrappers(
        list(group or []), home_team_name, away_team_name,
    )
    if not entries:
        return None

    primary = select_primary_market(entries)
    if primary is None:
        return None

    ordered_entries = [primary] + [
        entry
        for entry in sorted(entries, key=lambda e: e.market.id)
        if entry.market.id != primary.market.id
    ]

    speaker = None
    for entry in ordered_entries:
        is_primary = entry.market.id == primary.market.id
        if not admissible_as_blend_speaker(
            entry.market,
            is_primary=is_primary,
            outcomes=entry.outcomes,
            # #4854: a book nobody has looked at since kickoff may not speak.
            # Passed here as well as in `admissible_speakers` because these are
            # the two places admission is asked, and they must not disagree —
            # the writer would publish a number the retirement then clears.
            event_commence_time=getattr(entry, "event_commence_time", None),
            # #5820, and passed in both places for the same reason: a settled
            # market refused here but admitted by `admissible_speakers` would
            # leave the retirement counting a speaker that cannot speak, and
            # the stale number would sit on the page unretired.
            event_has_result=getattr(entry, "event_has_result", None),
        ):
            continue
        found = _reading_for_entry(entry, home_team_name, away_team_name)
        if found is not None:
            speaker = entry
            matchup, home_prob, outcome, yes_prob, away_prob, draw_prob = found
            break
    if speaker is None:
        return None

    devigged = False
    # EVERY MARKET THAT MOVES THE NUMBER, in the order it moved it. The speaker
    # is always the first; a devig sibling that is admitted joins it. This is
    # what the record names (CERT-2646) — see `_market_ref`.
    contributors = [speaker.market]
    # The same list one level down, in ROWS rather than markets (#5661). The
    # markets answer "what substantiates this number"; the rows answer "when was
    # it last seen", and a stamp needs the second. Kept in lockstep with
    # `contributors` below — if one grows an entry the other must.
    contributing_outcomes = [outcome]
    # Retain the actual pre-average transformations alongside their rows. A
    # named speaker must never confer its proof on an unproven sibling.
    orientation_contributors = [(speaker, home_prob, outcome, yes_prob)]

    # #10090: Kalshi stores the two independent player YES
    # contracts as outcome rows of one event-level market. Apply the existing
    # mean(home YES, 1-away YES) rule to this positively identified tennis pair.
    # Other formats, incomplete pairs and unknown identities retain their reading.
    bundled_pair = None
    parent_ticker = (getattr(speaker.market, "external_id", None) or "").upper()
    # #10090: the WS owner may require present book proof for this
    # new bundled branch. Poll/matcher callers retain their observation-clock
    # behavior. No row timestamp or composite freshness clock is changed.
    bundled_book_scope = (
        speaker.market.source == "kalshi"
        and parent_ticker.startswith("KXATPCHALLENGERMATCH-")
        and len(parent_ticker.split("-")) == 2
        and len(speaker.outcomes) == 2
        and _is_unique_named_home_quote(speaker, outcome, home_team_name, away_team_name)
        and any(row is not outcome
                and _is_unique_named_home_quote(speaker, row, away_team_name, home_team_name)
                for row in speaker.outcomes)
        and len({getattr(row, "external_id", None) for row in speaker.outcomes}) == 2
        and all((getattr(row, "external_id", None) or "").upper().startswith(parent_ticker + "-")
                and len((getattr(row, "external_id", None) or "").split("-")) == 3
                for row in speaker.outcomes)
    )
    def book_proves(row, *, primary=False):
        if not require_current_book_midpoint or not bundled_book_scope:
            return True
        from decimal import Decimal, InvalidOperation
        proven = False
        try:
            lookup = (current_book_primary_price if primary and current_book_primary_price is not None
                      else current_book_midpoint)
            midpoint = None if lookup is None else lookup(getattr(row, "external_id", None))
            proven = (midpoint is not None
                      and Decimal(str(row.current_probability)) == midpoint)
            if not proven and primary and current_primary_input is not None:
                value = current_primary_input(row)
                proven = value is not None and Decimal(str(row.current_probability)) == Decimal(str(value))
        except (TypeError, ValueError, InvalidOperation):
            pass
        if not proven and current_book_refused is not None:
            current_book_refused()
        return proven

    if require_current_book_midpoint and bundled_book_scope:
        # A refused pair must not fall back to the same unproved home row.
        if (getattr(speaker, "event_has_result", None)
                or any(getattr(row, "is_winner", None) is not None
                       or getattr(row, "resolution_source", None) is not None
                       for row in speaker.outcomes)
                or not book_proves(outcome, primary=True)):
            return None

    if (
        sum(1 for entry in entries if entry.market.source == "kalshi"
            and feeds_win_prob_blend(getattr(entry.market, "external_id", None) or "")) == 1
        and speaker.market.source == "kalshi"
        and parent_ticker.startswith("KXATPCHALLENGERMATCH-")
        and len(parent_ticker.split("-")) == 2
        and len(speaker.outcomes) == 2
        and _is_unique_named_home_quote(speaker, outcome, home_team_name, away_team_name)
    ):
        other = next(row for row in speaker.outcomes if row is not outcome)
        tickers = [(getattr(row, "external_id", None) or "").upper() for row in speaker.outcomes]
        if (
            _is_unique_named_home_quote(speaker, other, away_team_name, home_team_name)
            and len(set(tickers)) == 2
            and all(t.startswith(parent_ticker + "-") and len(t.split("-")) == 3 for t in tickers)
            and other.current_probability is not None
            and 0.0 < float(other.current_probability) < 1.0
            and 0.0 < yes_prob < 1.0
            and abs(yes_prob + float(other.current_probability) - 1.0) <= 0.15
            and _bundled_pair_observed_since_start(speaker)
            and book_proves(outcome)
            and book_proves(other)
            and all(getattr(row, "is_winner", None) is None and getattr(row, "resolution_source", None) is None for row in speaker.outcomes)
        ):
            bundled_pair = other
    if bundled_pair is not None:
        other_yes = float(bundled_pair.current_probability)
        home_prob = (home_prob + 1.0 - other_yes) / 2.0
        devigged = True
        away_prob = draw_prob = None
        contributing_outcomes.append(bundled_pair)
        orientation_contributors.append((speaker, 1.0 - other_yes, bundled_pair, other_yes))

    if len(entries) == 2:
        for sibling in entries:
            if sibling.market.id == speaker.market.id:
                continue
            # ── A CONTRIBUTOR IS GATED LIKE A SPEAKER (CERT-2646) ────────────
            #
            # This half of the average was gated for Kalshi and NOT AT ALL for
            # anything else, while the record named only the speaker. So an
            # admitted 60% winner averaged with a gate-refused 20% Polymarket
            # First-Team-to-Score derivative served 40%, `devigged=True`,
            # stamped `verified` / `full_event_winner` and naming only the
            # winner: a composite substantiated by one of its two halves, which
            # is precisely the class #5311 exists to end. A market that moves
            # the number is a speaker for it, whatever we call the variable.
            #
            # THE INSTRUMENT IS PER SOURCE, and that is not tidiness — the two
            # recognizers disagree and each is right about its own source:
            #
            #   * Kalshi keeps `is_game_winner_market`, the TICKER rule
            #     (`feeds_win_prob_blend`), exactly as before. The class
            #     recognizer would be a regression here: measured, it reads
            #     False on `Fight Night: Silva vs Delgado`
            #     (`KXUFCFIGHT-26SEP12SILDEL`) because the colon stops the title
            #     being a bare matchup and no winner word appears — a real fight
            #     winner, refused. This is `admissible_as_blend_speaker`'s own
            #     documented asymmetry and this queue does not move it.
            #   * Every other source has no ticker signal — that absence IS the
            #     defect — so the class recognizer decides, via
            #     `admissible_as_blend_speaker(..., is_primary=False)`. A
            #     contributor is never "the primary" for admission purposes:
            #     the exemption exists for the row the live writers have always
            #     trusted to SPEAK, not for a second row averaged into it.
            #     Measured on the same names: `Zverev vs. Khachanov` and
            #     `Chicago Cubs vs Pittsburgh Pirates` admitted, `First Team to
            #     Score`, `Total Corners` and `St. Louis City SC 2 - 2 Minnesota
            #     United FC` refused.
            #
            # The earlier comment here warned that applying the predicate
            # unconditionally would retire the Polymarket devig. That is true of
            # `live_blend.is_game_winner_market`, which is hard-False off
            # Kalshi, and NOT of the class recognizer — two different functions
            # that share a name. Which one you reach for is the whole question.
            #
            # The Kalshi tennis case the original check was built for still
            # holds: `kxatpsetwinner` carries the same two player names as
            # `kxatpmatch`, so the mean of "wins the match" and "wins set 2"
            # would be stamped as the moneyline — a number belonging to neither
            # question. For a genuine per-team pair both markets share one
            # prefix, so the gate is a no-op there.
            if sibling.market.source == "kalshi":
                if not is_game_winner_market(sibling.market):
                    continue
                # #5820 reaches this arm too. The Kalshi branch does not call
                # `admissible_as_blend_speaker` — it asks the ticker rule
                # directly — so the settled clause has to be asked here or a
                # settled half of a per-team pair is averaged into a live one.
                # Rare by construction (a Kalshi pair settles together) and
                # asked anyway, because "rare" is how the second copy of an
                # admission rule goes quietly out of step (#1951).
                if getattr(
                    sibling, "event_has_result", None
                ) is False and market_assigned_settled(
                    sibling.market, list(sibling.outcomes or [])
                ):
                    continue
            elif not admissible_as_blend_speaker(
                sibling.market,
                is_primary=False,
                outcomes=sibling.outcomes,
                # A CONTRIBUTOR IS GATED LIKE A SPEAKER (CERT-2646), and #4854
                # is part of the gate now. Without this the devig could average
                # a live price with a pre-kickoff one and publish the mean.
                event_commence_time=getattr(sibling, "event_commence_time", None),
                # And #5820 for the same reason one rung up: a contributor is
                # gated like a speaker, so a settled sibling may not be averaged
                # into a live number either.
                event_has_result=getattr(sibling, "event_has_result", None),
            ):
                continue
            sibling_reading = _home_probability_for_market(
                sibling, matchup, home_team_name, away_team_name,
            )
            if sibling_reading is not None:
                home_prob = (home_prob + sibling_reading[0]) / 2.0
                devigged = True
                # A DEVIGGED COMPOSITE CANNOT CARRY A PARTITION (#6277). The
                # published home number is now the mean of two markets, and the
                # away/draw members belong to one of them; `home + away + draw`
                # would no longer sum to anything, so the triple stops being a
                # partition at the exact moment it stops being one market's
                # reading. Dropped rather than re-derived: the honest second slot
                # for a composite is the one it has always had, the complement,
                # and `BlendReading`'s contract is both members or neither.
                #
                # Unreachable today and asserted anyway — Kalshi's per-team pair
                # is the devig, and a three-way game winner is a single market,
                # so no production group is both. "Rare" is how the second copy
                # of an invariant goes quietly out of step (#1951).
                away_prob = draw_prob = None
                contributors.append(sibling.market)
                # `_home_probability_for_market` returns (prob, outcome, yes):
                # the sibling's own row, which until #5661 was discarded here.
                # It is half the published number and it ages on its own fetch.
                contributing_outcomes.append(sibling_reading[1])
                orientation_contributors.append((sibling, *sibling_reading))

    return BlendReading(
        home_probability=home_prob,
        market=speaker.market,
        outcome=outcome,
        yes_probability=yes_prob,
        devigged=devigged,
        named_two_way_devig=(
            devigged
            and _is_named_two_way_devig(
                orientation_contributors, home_team_name, away_team_name
            )
        ),
        named_home_quote=(
            not devigged
            and home_prob == yes_prob
            and _is_unique_named_home_quote(
                speaker, outcome, home_team_name, away_team_name
            )
        ),
        away_probability=away_prob,
        draw_probability=draw_prob,
        contributing_outcomes=tuple(contributing_outcomes),
        # `speaker.market`, never `primary.market`: the loop above falls through
        # the group until a market can speak, so those are not always the same
        # row. Naming the primary here would be worse than naming nothing — it
        # would substantiate a reading with a market that did not produce it.
        #
        # `contributors` names the OTHER half of a devig for the same reason one
        # step out: a composite is not the price of the market that happened to
        # speak first. `verified_record` drops the list when it holds only the
        # speaker, so a single-market reading is unchanged on the wire.
        eligibility=verified_record(
            rule=BLEND_ADMISSION_RULE,
            market_id=getattr(speaker.market, "id", None),
            source_market_id=getattr(speaker.market, "external_id", None),
            # CU-1 clause (2) (#5273): name the KIND of question the speaker
            # asks, off the understanding the poller stamped on its row. Read
            # from the SPEAKER for the same reason `market_id` is — the loop
            # falls through the group, so the speaker and the primary are not
            # always the same row, and typing the primary here would describe a
            # market that did not produce the number.
            #
            # `None` whenever the row carries no readable understanding, which
            # is every row until the poller has re-served it. That is the
            # additive path on purpose: the key is simply absent, `to_entry`
            # drops it, and nothing about admission changes — this records what
            # spoke, it does not decide what may.
            semantic_type=semantic_type_for_market(speaker.market),
            contributors=[_market_ref(m) for m in contributors],
        ),
    )

"""Lead the Discover deck with tonight's games (Alex ruling 2026-08-08(d)(1)).

The finding: `bainluck.com` returned 55 cards with ZERO game events, led by
"Will the U.S. confirm that aliens exist?" and "Hantavirus pandemic in 2026?".
That was *designed* behaviour — Discover demotes non-exceptional events so
futures can compete — and it was the right design for a pure discovery surface.
It became wrong the moment "find tonight's game" was named a north-star task,
because the default page could not start that task.

**Ruled: during a live season the landing page leads with tonight's games — live
or starting soon — with the Discover mix below.**

DESIGN: PROMOTE, DO NOT UN-DEMOTE
---------------------------------
The obvious implementation is to relax the demotion cap. This does not do that,
deliberately. The demotion is load-bearing for the rest of Discover, and #1091
is the standing lesson that changing a feed cap is exactly how the Sports tab
got emptied. Instead this is a **pure stable reorder** in the same shape as
`_pin_marquee_items`: it moves a bounded number of already-present items to the
front, touches no score, drops nothing, and returns the input unchanged on any
error. It cannot empty anything, because it removes nothing.

"DURING A LIVE SEASON" NEEDS NO CALENDAR
---------------------------------------
Nothing here consults a season window. If no game is live or imminent, the
eligible set is empty and the pass is a no-op — which is precisely the correct
behaviour out of season, and one less thing to keep in sync with reality
(`season_windows` exists, but a rule that self-answers is better than a rule
that needs a lookup to be right).

NOT A SCOREBOARD
----------------
The ruling says lead with tonight's games, not show every game. `MAX_LEAD` caps
it at a handful, and games without team media are ineligible — the same bar
`_filter_discover_event_noise` already applies, and the reason a minor-league
fixture must never be the first thing a reader sees. (Alex's Kalshi pass caught
that exact failure in search: "Lehigh Valley IronPigs at Worcester Red Sox"
outranking the actual MLB game.) Since #8398 a ``pro_minor`` league class is
ineligible too, because the media bar alone let a crest-carrying minor-league game
through; since #8674 the media bar needs a crest on BOTH sides, because one was
enough to lead with a grey letter box where the other team belongs.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.utils.league_classification import get_league_class, is_not_promoted_league
from app.utils.sports_first_page_rails import SCHEDULED_TIPOFF_GRACE

__all__ = [
    "MAX_LEAD",
    "SOON_WINDOW_HOURS",
    "MARQUEE_PIN_KEY",
    "select_tonights_games",
    "lead_with_tonights_games",
    "compose_lead",
]

# The flag `_score_*` sets on a calendar-flagged marquee that is currently live.
# Named here because `compose_lead` is now the single place the marquee prefix
# and the tonight-games prefix are decided together, so the key has to be
# readable from this module rather than only from the route.
MARQUEE_PIN_KEY = "_marquee_pin"

# How many games may lead the deck. Enough to answer "what's on tonight",
# far short of a scoreboard.
MAX_LEAD = 3

# How far ahead "starting soon" reaches. Wide enough to cover the pre-game
# window a reader is actually thinking about, narrow enough that a lunchtime
# visit does not lead with a game eight hours away.
SOON_WINDOW_HOURS = 4


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _paints_a_crest(team_data: Any) -> bool:
    """Does this side of the card render a crest rather than the letter box?"""
    return isinstance(team_data, dict) and bool(team_data.get("logo_small"))


def _is_eligible(
    item: dict,
    now: datetime,
    soon_window_hours: int,
    protected_event_ids: set[int] | None = None,
) -> bool:
    """A game a reader would call 'on tonight' — live, or about to start.

    Deliberately strict. Every rejection below keeps an item in the Discover
    mix where it already was; none of them removes anything.

    ``protected_event_ids`` is the set the ADMISSION arm already selected for
    this request (#4898's ``_imminent_marquee_kickoff_ids``). Such an id widens
    the kickoff window and NOTHING else: every other rejection below — finished,
    suspended, media-less, start time in the past — still applies to it. See
    :func:`compose_lead` for why the window is the only gate that may differ.
    """
    if item.get("type") != "event":
        return False

    data = item.get("data") or {}
    status = (data.get("status") or "").strip().lower()

    # A finished game is not "tonight's game" — it is a result, and the settled
    # surfaces own it. Leading with one would be the opposite of the ruling.
    #
    # `suspended` (live/048) is rejected HERE, explicitly, rather than being left
    # to the `return False` at the bottom. The outcome is identical today; the
    # difference is that the rejection is now a decision on the record — a match
    # nobody is watching is not the game to LEAD the deck with, however true its
    # card is. It still appears in the mix (this pass only re-orders), so the
    # rejection costs the reader nothing and buys the next editor a reason.
    if status in {
        "completed",
        "closed",
        "suspended",
        "postponed",
        "cancelled",
        "canceled",
    }:
        return False

    # No logos, no lead slot — and it takes BOTH (#8674). The bar used to be
    # `home_team_data or away_team_data`, so one side's crest carried a game
    # whose other side renders as the card's grey letter box: a live Nations
    # League match led Discover at slot 2 (score 35) with the Northern Ireland
    # flag beside a grey `GEO`, and #8398's Real Madrid crest beside a grey
    # `BAS` was the same leak. The test is the field the card actually paints
    # (`EventCard.tsx`: `<side>_team_data.logo_small`, else the letter box).
    # Measured 2026-09-25 18:25Z across 79 served event cards: every MLB, NHL
    # and NCAAF card with team data carried both crests except one (San Diego
    # State @ Toledo), so this moves the half-identified games and nothing else.
    if not (
        _paints_a_crest(data.get("home_team_data"))
        and _paints_a_crest(data.get("away_team_data"))
    ):
        return False

    # The media bar was the stand-in for "minor league" and it leaks even with
    # both crests: a crest can come from a namesake club's row (#8398 — a live
    # EuroLeague game, capped at 35, led Discover over MLB games starting in 30
    # minutes because Real Madrid resolved to the football club's logo). So the
    # rule the docstring states is checked on the league class itself. The game
    # keeps its ranked place in the mix; only the lead slot is refused.
    # Ruling 645 (#14727): the same for a league the product does not promote.
    # Mestis is one of the three and sits in no league class.
    sport_key = data.get("sport") or ""
    if get_league_class(sport_key) == "pro_minor" or is_not_promoted_league(sport_key):
        return False

    if status == "live":
        # A live game that paints no score does not lead. The card's scoreboard
        # is `home_score`/`away_score` and nothing else (`EventCard.tsx` prints
        # each only when it is non-null), so with both null the reader gets the
        # word "Live" between two crests and a price — no game on the screen.
        # Production 2026-09-26 13:47Z: Napoli @ Juventus (15319146, a
        # Kalshi-minted row with no provider id, #5697's population) led
        # Discover at slot 1 with score 35, 3h17m after a 10:30Z kickoff, no
        # score, "Juventus 99%" — a match that was over, still reading live.
        # A 0-0 kickoff carries 0/0, not null, so it still leads; the row's
        # state is lane1/live's to repair, and this refuses only the lead slot.
        if data.get("home_score") is None and data.get("away_score") is None:
            return False
        return True

    if status in {"scheduled", "upcoming", "pre", ""}:
        commence = _parse_dt(data.get("commence_time"))
        if commence is None:
            return False
        # Inside the window, or inside ``SCHEDULED_TIPOFF_GRACE`` (#14086) past
        # listed tip-off while still ``scheduled`` waiting for the first live
        # reading; strictly past the grace bound still drops out as a lagging row.
        # Applies to protected ids too so this pass stays aligned with the
        # admission arm feeding it (#4898).
        delta = commence - now
        if delta < -SCHEDULED_TIPOFF_GRACE:
            return False
        if delta <= timedelta(hours=soon_window_hours):
            return True
        # Outside the lead pass's own window, but the admission arm chose this
        # game for THIS request — so it leads from the arm's window, not from a
        # second one this pass would have to be kept in sync with.
        return bool(protected_event_ids) and data.get("id") in protected_event_ids

    return False


def _is_marquee_game(item: dict) -> bool:
    """Tier 1, read off the card's tags (the feed computes them from the sport
    key when it builds the card, so every NFL, NBA, MLB, NHL and top-soccer game
    carries it).

    The marquee line ``routes/feed._discover_event_is_marquee`` draws for the
    arms on either side of the live window (#4898 before kickoff, #4681 after the
    final). Mirrored rather than imported, because this module cannot import the
    route; a test asserts the two agree.
    """
    data = item.get("data") or {}
    return "tier:1" in (data.get("event_tags") or [])


def _lead_rank(item: dict) -> float:
    """The rank the lead orders by, the score the feed already gave the card."""
    return float(item.get("_rank_score") or item.get("score") or 0)


def _league_turns(items: list[dict]) -> dict[int, int]:
    """Each live marquee game's turn within its own league: 0 for the league's
    best-ranked live game, 1 for its second, and so on.

    #12368 (b), Fable's call 6:03 PM PT Mon Nov 9: one lead seat per top-tier
    league before a second game from the same league. Turns are taken in the
    order the marquee group already uses, rank first and the input order on a
    tie (``sorted`` is stable), so a league's games never change places with
    each other. Keyed by ``id()`` because the caller holds these same dicts.
    """
    turns: dict[int, int] = {}
    taken: dict[str | None, int] = {}
    live_marquee = [
        it
        for it in items
        if ((it.get("data") or {}).get("status") or "").strip().lower() == "live"
        and _is_marquee_game(it)
    ]
    for it in sorted(live_marquee, key=lambda it: -_lead_rank(it)):
        league = (it.get("data") or {}).get("sport")
        turns[id(it)] = taken.get(league, 0)
        taken[league] = turns[id(it)] + 1
    return turns


def _lead_sort_key(item: dict, now: datetime, league_turn: int = 0) -> tuple:
    """Live games first, then the soonest to start.

    Within the live tier a marquee game comes first, and the existing rank order
    decides inside each group — this pass re-orders, it does not re-judge.

    #12368 — the marquee group is what makes "a marquee live game still beats a
    routine one" true on Discover. It used to be left to rank, and on Discover
    rank cannot carry it: a live game's score reads drama (closeness, lead
    changes, momentum), and the demotion caps a game without enough of it at 35.
    A first-quarter game has had little time to make any, so a game with more
    drama, in any league, outranks it. Sun Nov 8 at 7:15 AM PT the live Bengals @
    Falcons game served at 35, behind a live EPL match at 97; at 10:16 AM seven
    NFL games were live and the three lead seats (11-13 once #5105 seats the
    opening) went to Princeton @ Siena, Panthers @ Bruins and Aston Villa @
    Manchester United. Before kickoff #4898 protects three marquee games into
    this lead; without this group that protection ended at kickoff, exactly when
    the reader came for the game.

    #12368 (b) — and inside the marquee group, ``league_turn`` (from
    :func:`_league_turns`) seats each top-tier league's best live game before
    any league's second. Mon Nov 9 at 5:45 PM PT the night's only NFL game,
    Bills @ Vikings (82), sat at seat 29 behind three live NBA games (98, 94,
    94) that held all three lead seats. On Sunday's page the turn changes
    nothing: the Bruins, Villa and one NFL game are each their league's first.
    """
    data = item.get("data") or {}
    status = (data.get("status") or "").strip().lower()
    if status == "live":
        marquee = _is_marquee_game(item)
        return (
            0,
            0 if marquee else 1,
            league_turn if marquee else 0,
            -_lead_rank(item),
        )
    commence = _parse_dt(data.get("commence_time"))
    seconds_away = (commence - now).total_seconds() if commence else float("inf")
    return (1, seconds_away, 0.0)


def select_tonights_games(
    feed_items: list[dict],
    now: datetime,
    max_lead: int = MAX_LEAD,
    soon_window_hours: int = SOON_WINDOW_HOURS,
    protected_event_ids: set[int] | None = None,
) -> list[dict]:
    """The bounded set of items that should lead, in the order they should lead.

    A protected game sorts by the SAME key as every other one — live first, then
    soonest to start — so widening the window never lets a game six hours out
    displace one starting in twenty minutes. It can only fill a slot the more
    imminent games did not.
    """
    eligible = [
        it
        for it in feed_items
        if _is_eligible(it, now, soon_window_hours, protected_event_ids)
    ]
    turns = _league_turns(eligible)
    eligible.sort(key=lambda it: _lead_sort_key(it, now, turns.get(id(it), 0)))
    return eligible[:max_lead]


def lead_with_tonights_games(
    feed_items: list[dict],
    now: datetime | None = None,
    max_lead: int = MAX_LEAD,
    soon_window_hours: int = SOON_WINDOW_HOURS,
) -> list[dict]:
    """Move up to ``max_lead`` live/imminent games to the front. Pure and stable.

    Everyone else keeps their relative order, nothing is dropped, no score is
    touched, and any error returns the input unchanged (gotcha #42/#43).
    """
    try:
        if not feed_items:
            return feed_items
        if now is None:
            now = datetime.now(timezone.utc)

        lead = select_tonights_games(feed_items, now, max_lead, soon_window_hours)
        if not lead:
            return feed_items

        lead_ids = {id(it) for it in lead}
        rest = [it for it in feed_items if id(it) not in lead_ids]
        return lead + rest
    except Exception:  # noqa: BLE001 — a reorder must never break the feed
        return feed_items


def compose_lead(
    feed_items: list[dict],
    now: datetime | None = None,
    *,
    include_tonights_games: bool = True,
    max_lead: int = MAX_LEAD,
    soon_window_hours: int = SOON_WINDOW_HOURS,
    protected_event_ids: set[int] | None = None,
) -> list[dict]:
    """The ONE ordering pass for the front of the Discover deck (C185).

    Returns ``[pinned marquees] + [up to max_lead tonight games] + [remainder]``,
    every slice in stable input order.

    ONE SELECTION DECISION, NOT TWO WINDOWS (T4-A1, #5099)
    -----------------------------------------------------
    ``protected_event_ids`` is #4898's admission set — the about-to-start
    marquee games the display chain already decided to KEEP this request. Before
    it was threaded here, admission and seating read two different windows:
    ``_DISCOVER_IMMINENT_KICKOFF_HOURS = 6`` decided what survived and
    ``SOON_WINDOW_HOURS = 4`` decided what led, so between T-6h and T-4h a
    marquee game was on the page but was not seated by this pass. Any top-three
    placement it had in that band came from whatever the diversity pass happened
    to do — measured, not argued: at T-6h/T-5h/T-4.5h the specimen sat at rank 3
    with this pass a no-op, and moved to rank 1 only at T-3h when its own window
    opened.

    Widening ``SOON_WINDOW_HOURS`` would have been the wrong fix twice over: it
    is C185's contract and it governs every routine game too. Passing the set
    the other pass already chose keeps ONE selection decision with two
    consumers, which is the same shape #4898 used for its two deleting passes.

    WHY THIS IS ONE FUNCTION AND NOT TWO PASSES
    -------------------------------------------
    It used to be two, run back to back in the route: ``_pin_marquee_items``
    returned ``pinned + rest``, and then ``lead_with_tonights_games`` returned
    ``lead + rest`` over that result. Both write a PREFIX, so they compose as
    last-writer-wins: the second pass hoisted a live/imminent game above the
    marquee the first pass had just pinned. The Open and the World Cup final
    lost the top slot to a routine game — the exact failure class the marquee
    pin exists to prevent.

    The route comment asserted the opposite ("It runs AFTER the marquee pin
    deliberately: an in-progress marquee concept … keeps the very top"), which
    is why the defect survived review: the code and the comment disagreed and
    the comment was the more convincing of the two. Two prefix-writers cannot be
    ordered into the intended result — running the marquee pass second would
    just invert which one loses. The composition has to be single.

    Ordering authority is ``tests/evals/fixtures/discover_lead_order_contract.json``
    (C185's eight-case corpus), which this function is bound to by
    ``tests/evals/test_discover_lead_order_contract.py``.

    Preserves every property of the two passes it replaces: pure, stable, no
    score touched, nothing dropped or duplicated, and any error returns the
    input unchanged (gotchas #42/#43).
    """
    try:
        if not feed_items:
            return feed_items
        if now is None:
            now = datetime.now(timezone.utc)

        pinned = [it for it in feed_items if it.get(MARQUEE_PIN_KEY)]
        unpinned = [it for it in feed_items if not it.get(MARQUEE_PIN_KEY)]

        # Selected from the UNPINNED items only. A marquee that is itself an
        # eligible game is already leading, so it must not also consume one of
        # the `max_lead` slots — that would silently shorten the game lead-in
        # while looking like a cap.
        games = (
            select_tonights_games(
                unpinned, now, max_lead, soon_window_hours, protected_event_ids
            )
            if include_tonights_games
            else []
        )

        if not pinned and not games:
            return feed_items

        game_ids = {id(it) for it in games}
        tail = [it for it in unpinned if id(it) not in game_ids]
        return pinned + games + tail
    except Exception:  # noqa: BLE001 — a reorder must never break the feed
        return feed_items

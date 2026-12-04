"""Personalization scoring for the unified feed.

Computes a multiplier (typically 0.15x–3.0x) applied to each feed item's
base interestingness score based on the user's preferences, favorite teams,
sport affinities, and team relationships (follow, local, alma_mater, rival).

Design principles:
- Anonymous users always get 1.0x (no change to base score)
- Users without onboarding completed still benefit from any favorites they've set
- Multiplier is computed on-the-fly, not stored in DB
- Rival bonus applies when the rival is *losing*, adding schadenfreude
- Sport affinities scale smoothly: high affinity boosts, low suppresses —
  and none of it excludes: a sport "Nah" is a rank signal (#1927)
- Stacking is capped to prevent extreme scores

Multiplier sources (applied additively, then clamped):
  base: 1.0
  + team_in_event: up to +0.8  (favorite team is playing)
  + rival_losing:  up to +0.5  (rival team is losing)
  + local_team:    up to +0.3  (team from user's home market)
  + alma_mater:    up to +0.3  (user's college team)
  + sport_affinity: -0.3 to +0.5  (based on sport_affinities dict)
  + pinned_item:   +0.3  (user explicitly pinned this)
  + minor_pro:     -0.2  (minor league with no team/sport affinity match)
  + roster_player: +0.4  (futures about a player on a followed team's roster)
  = clamped to [0.15, 3.0]
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

from app.utils.feed_market_quality import _SPORTS_CATEGORIES
from app.utils.league_classification import get_league_class

logger = logging.getLogger(__name__)


def _is_sports_candidate(
    sport_key: Optional[str],
    sport_category: Optional[str],
) -> bool:
    """Whether a futures candidate is a genuine sports card.

    Queue #255 Item 2: the implicit sport-affinity "Nah" must apply ONLY to
    actual sports candidates. A user who picked one sport during onboarding did
    not thereby ask for "less politics/economics/tech/etc." — those non-sports
    futures must flow through the bounded Discover category/feature
    personalization instead of being hard-suppressed by an unmatched sports key.

    A candidate is sports if it carries a sport_key (all game-shaped futures do)
    or its category is a known sports category (reuses the canonical set from
    ``feed_market_quality`` so the two never drift).
    """
    if sport_key:
        return True
    cat = (sport_category or "").strip().lower()
    return cat in _SPORTS_CATEGORIES


# --- Constants ---

# Team relationship multiplier bonuses
FOLLOW_BONUS = 0.8       # User explicitly follows this team
LOCAL_BONUS = 0.3         # Team is from user's home market
ALMA_MATER_BONUS = 0.3   # User's college/university team
RIVAL_LOSING_BONUS = 0.5 # Rival is currently losing (schadenfreude)
RIVAL_PLAYING_BONUS = 0.2  # Rival is playing (interest even if not losing)
PINNED_BONUS = 0.3        # User has this item pinned
MINOR_PRO_PENALTY = -0.2  # Minor league with no team/sport affinity match
ROSTER_PLAYER_BONUS = 0.4 # Futures about a player on a followed team's roster
CATEGORY_INTEREST_MAX_BONUS = 0.18  # Recent Discover opens/shares by category
CATEGORY_DISMISS_MAX_PENALTY = -0.40  # Recent Discover dismisses by category (BR54: escalated from -0.15)
CATEGORY_DISMISS_5_SWIPE_MAX_PENALTY = -0.60
CATEGORY_DISMISS_8_SWIPE_MAX_PENALTY = -0.80
FEATURE_INTEREST_MAX_BONUS = 0.12  # Recent Discover swipes by story/entity feature
FEATURE_DISLIKE_MAX_PENALTY = -0.25  # Soft "less like this" by story/entity feature
SEMANTIC_DISMISS_SIMILARITY_THRESHOLD = 0.60
SEMANTIC_DISMISS_PENALTY = -0.30

# Sport affinity thresholds
HIGH_AFFINITY_THRESHOLD = 0.5   # sport_affinities value above this = boost
LOW_AFFINITY_THRESHOLD = 0.2    # below this = suppress
NAH_AFFINITY_THRESHOLD = 0.05   # at or below this = strong suppress ("Nah" = 0.0)
MORE_AFFINITY_VALUE = 1.0
NORMAL_AFFINITY_VALUE = 0.3
LESS_AFFINITY_VALUE = 0.1
HIDE_AFFINITY_VALUE = -1.0      # #14346: explicit "Hide" in Preferences
HIDE_AFFINITY_THRESHOLD = -0.5  # <= this hides on Discover (0.0 "Nah" maps to Less)
HIGH_AFFINITY_BONUS = 0.5       # boost for high-affinity sports
LOW_AFFINITY_PENALTY = -0.3     # penalty for low-affinity sports ("If wild" = 0.1)
NAH_AFFINITY_PENALTY = -0.6     # stronger penalty for "Nah" (0.0) sports


def is_hide_affinity_value(value: Optional[float]) -> bool:
    """Single shared predicate for whether a stored affinity value means Hide."""
    return value is not None and value <= HIDE_AFFINITY_THRESHOLD


def normalize_sport_affinity_tier(value: Optional[float]) -> str:
    """Map stored ``sport_affinities`` values (including legacy 0.0) to Decision 548: A tiers.

    ``1.0`` -> ``"more"``, ``0.3`` -> ``"normal"``, ``0.1`` and legacy ``0.0`` ("Nah") -> ``"less"``,
    values passing :func:`is_hide_affinity_value` (``<= -0.5``, written ``-1.0``) -> ``"hide"``.
    Absent (``None``) returns ``"unset"``.
    """
    if value is None:
        return "unset"
    if is_hide_affinity_value(value):
        return "hide"
    if value >= HIGH_AFFINITY_THRESHOLD:
        return "more"
    if value >= LOW_AFFINITY_THRESHOLD:
        return "normal"
    return "less"

#: The team relationships the reader PERFORMED — a follow, a home metro, a school.
#: #1927: these keep a game out of the sport-"Nah" hard delete, because the reader
#: named this team after (and independently of) whatever they said about the sport
#: at onboarding. `rival` is deliberately absent: it is inferred from a follow, not
#: declared, and a rival's game is a suggestion rather than a request.
STANDING_TEAM_RELATIONSHIPS = frozenset({"follow", "local", "alma_mater"})


def followed_team_ids_from_ctx(ctx: Any) -> frozenset[int]:
    """Extract standing-followed team IDs (follow/local/alma_mater) from personalization ctx."""
    relations = getattr(ctx, "team_relations", None)
    if not isinstance(relations, dict):
        return frozenset()
    out: set[int] = set()
    for tid, rels in relations.items():
        if not isinstance(tid, int) or isinstance(tid, bool) or not rels:
            continue
        if set(rels) & STANDING_TEAM_RELATIONSHIPS:
            out.add(tid)
    return frozenset(out)

# Clamp range
MIN_MULTIPLIER = 0.15
MAX_MULTIPLIER = 3.0


@dataclass
class PersonalizationContext:
    """Pre-loaded user personalization data for efficient feed scoring.

    Load once per feed request, then pass to compute_multiplier for each item.
    """
    # team_id → set of relation_types (e.g., {1: {"follow", "local"}, 5: {"rival"}})
    team_relations: dict[int, set[str]] = field(default_factory=dict)
    # team_id → weight from UserFavorite (default 1.0)
    team_weights: dict[int, float] = field(default_factory=dict)
    # sport_key → affinity score (0.0-1.0), e.g., {"basketball_nba": 1.0}
    sport_affinities: dict[str, float] = field(default_factory=dict)
    # Set of pinned event IDs
    pinned_event_ids: set[int] = field(default_factory=set)
    # Set of pinned futures market IDs
    pinned_futures_ids: set[int] = field(default_factory=set)
    # Set of player names from followed teams' rosters (lowercased)
    roster_player_names: set[str] = field(default_factory=set)
    # category → bounded multiplier delta from recent Discover interactions
    discover_category_affinities: dict[str, float] = field(default_factory=dict)
    # category → count of recent negative Discover swipes (dismiss/unlike)
    discover_category_negative_counts: dict[str, int] = field(default_factory=dict)
    # feature token → bounded multiplier delta from recent Discover interactions
    # Examples: "archetype:culture_moment", "entity:noah_kahan".
    discover_feature_affinities: dict[str, float] = field(default_factory=dict)
    # Up to 50 most-recent negative-swipe semantic token sets. Used for a
    # bounded soft penalty when a new card is similar but lacks a shared story key.
    recent_dismissed_feature_token_sets: list[set[str]] = field(default_factory=list)
    # Exact Discover cards recently shown/dismissed. Used for feed hygiene, not
    # broad ranking: avoid showing the same stale card repeatedly.
    recent_seen_event_ids: set[int] = field(default_factory=set)
    recent_seen_futures_ids: set[int] = field(default_factory=set)
    recent_seen_keys: set[str] = field(default_factory=set)
    # item_id → last-impression timestamp (within the seen window). Powers bounded
    # card recycling for exhausted feeds: a seen card can be re-shown after
    # FEED_RECYCLE_AFTER_HOURS if it's still live or has moved materially, instead
    # of walling heavy users at "all caught up".
    recent_seen_event_at: dict[int, datetime] = field(default_factory=dict)
    recent_seen_futures_at: dict[int, datetime] = field(default_factory=dict)
    recent_dismissed_event_ids: set[int] = field(default_factory=set)
    recent_dismissed_futures_ids: set[int] = field(default_factory=set)
    # Dismissed cards whose id is a STRING KEY, not a row id — concept cards
    # (`event:f1:spanish-grand-prix-winner`), tournaments (`the_open`) and
    # bundles. The two sets above are `int` because a game and a market are
    # rows; these cards are not, so their swipes had nowhere to land and were
    # dropped on an `int()` parse. Kept as one set across item types because the
    # key already names its own kind and because the surfaces disagree about the
    # label they send for the same card (native says `concept`, web says `grid`).
    recent_dismissed_keys: set[str] = field(default_factory=set)
    recent_dismissed_story_keys: set[str] = field(default_factory=set)
    recent_dismissed_group_ids: set[str] = field(default_factory=set)
    # Whether this is a real user context (vs anonymous)
    is_authenticated: bool = False


def is_returning_reader(ctx: Optional[PersonalizationContext]) -> bool:
    """Return True when ``ctx`` carries prior Discover impression or swipe state (#12376, Decide 32-C)."""
    if ctx is None:
        return False
    return bool(
        ctx.recent_seen_event_ids
        or ctx.recent_seen_futures_ids
        or ctx.recent_seen_keys
        or ctx.recent_dismissed_event_ids
        or ctx.recent_dismissed_futures_ids
        or ctx.recent_dismissed_keys
    )


def is_new_discover_reader(ctx: Optional[PersonalizationContext]) -> bool:
    """Return True when ``ctx`` carries no first-run picks, follows, or pins (#14204, 528: A).

    Impressions, swipes, and dismissals do not end new-reader seat protection;
    they continue shaping ranking from seat 4 onward as today.
    """
    if ctx is None:
        return True
    return not bool(
        ctx.team_relations
        or ctx.team_weights
        or ctx.sport_affinities
        or ctx.pinned_event_ids
        or ctx.pinned_futures_ids
        or ctx.roster_player_names
    )


@dataclass
class PersonalizationResult:
    """Result of personalization scoring for a single feed item."""
    multiplier: float = 1.0
    reasons: list[str] = field(default_factory=list)
    is_personalized: bool = False
    #: The same multiplier with the DISMISSAL downrank left out — the number an
    #: admission gate is allowed to read. CERT-2676.
    #:
    #: "Personalization is bounded and latency-safe — left-swipe is a soft
    #: downrank, never a hard dismissal" (CLAUDE.md, the Discover operating
    #: rules). `multiplier` alone cannot honour that, because every admission
    #: gate in `routes/feed.py` compares `base_score * multiplier` against a
    #: floor: at the eight-swipe rung the multiplier is 0.20, so base scores of
    #: 40/60/98 arrive at the gate as 7/11/19 and every one of them is dropped.
    #: The reader who swiped eight football cards away did not ask to stop
    #: seeing football — they asked to see less of it — and #1091's rule is that
    #: game events are never capped into an empty tab.
    #:
    #: Deliberately NOT "the multiplier without any penalty". What is lifted
    #: out is every RANK-ONLY negative term: EVERY NEGATIVE TERM A SWIPE WROTE
    #: — the category dismissal, the feature dislike, and the semantic
    #: resemblance penalty — and, since #1927's wide half, the sport "Nah"
    #: penalty too. `rank` still sees all of them, which is the point.
    #:
    #: The "Nah" term moved from "intentional exclusion" to "rank-only" on
    #: Alex's ruling of 2026-09-17: "a nah swipe should NOT hide the whole
    #: sport … Swiping needs to be a ranking signal, not a death certificate."
    #: A stored `baseball_mlb: 0.0` and a sport that is simply absent from the
    #: reader's affinities both produce `sport_nah`, and neither is allowed to
    #: decide eligibility — the row cannot say how the value got there, and a
    #: missing preference is not an explicit rejection. What DOES stay inside
    #: this number is "only if it's wild" (`sport_suppress`): that is a
    #: separate explicit control whose whole meaning is a higher bar, and its
    #: interpretation is unchanged.
    #:
    #: That list is a description, not the contract, and it is not the thing to
    #: extend when a fourth term appears. CERT-2672/2676/2681 were three
    #: presentations of ONE defect found three times because each was repaired
    #: by name: first the category term did not reach NFL cards, then it decided
    #: admission at two gates, then at a third, then the feature and semantic
    #: terms turned out to decide it too. The contract is the invariant, and it
    #: is pinned as one: for a reader whose ONLY signal is swipes, this is
    #: exactly 1.0 — see `test_no_swipe_derived_term_of_any_name_reaches_admission`
    #: — and for a reader whose only NEGATIVE signal is a sport Nah it is also
    #: exactly 1.0 (`test_swipes_rank_never_hide_a_sport_1927.py`).
    admission_multiplier: float = 1.0

    #: True when the sport-affinity dial read "Nah" for this card — an explicit
    #: `<= NAH_AFFINITY_THRESHOLD` value OR an absent sport (implicit). #1927.
    #:
    #: A field rather than `any("sport_nah" in r for r in reasons)` for the same
    #: reason `has_standing_team_relationship` is one: the reason strings are a
    #: display vocabulary, and the gate that parsed them was the defect. Read
    #: by `routes/feed.py` only to apply the championship/playoff RANK floor in
    #: a Nah sport; nothing reads it to exclude.
    sport_nah: bool = False

    #: True when the reader has a STANDING relationship with one of the teams in
    #: this matchup — a follow, their home metro, or their alma mater. #1927.
    #:
    #: Only the event scorer sets it; futures have no home/away pair to relate to,
    #: so the futures path leaves it False and its own gate is untouched.
    #:
    #: Why it is a field and not `any("your_team" in r for r in reasons)`: the
    #: reason strings are a display vocabulary. `rival_playing` is also a team
    #: relationship and is deliberately NOT one of these three — a rival's game is
    #: not a game the reader asked for, it is one the scorer thinks they might
    #: enjoy — and a string test would have to encode that distinction in a
    #: substring match that reads as a typo. The three that count are the three
    #: the reader performed: they tapped follow, they set a home location, they
    #: named a school.
    has_standing_team_relationship: bool = False


def sport_affinity_term(
    ctx: PersonalizationContext,
    *,
    sport_key: Optional[str],
    sport_category: Optional[str] = None,
) -> tuple[float, Optional[str]]:
    """THE ONE sport-affinity dial, for every sports card type. #1927.

    Returns ``(bonus, reason)``: the additive multiplier term the reader's
    stored sport affinities contribute to this card, and its display reason
    (``sport_boost`` / ``sport_suppress`` / ``sport_nah``), or ``(0.0, None)``
    when the dial has nothing to say.

    One function rather than the two inline copies the event and futures
    scorers used to carry, and rather than a third and fourth for concept and
    tournament cards, because the contract has to be the same everywhere it is
    read: the dial RANKS. It never decides eligibility — see
    ``PersonalizationResult.admission_multiplier`` for where its Nah term is
    held out of the admission number, and ``routes/feed.py``'s keyed-item pass
    for the card types that have no admission gate at all.

    What it reads, in order, all pre-existing:

    * nothing, when the reader has no stored affinities (anonymous, or signed in
      and never onboarded) — the dial is silent, not "Nah";
    * nothing, when the card is not a sports card (``_is_sports_candidate``,
      Queue #255 Item 2) — politics is not a sport the reader skipped;
    * ``_lookup_sport_affinity`` on ``sport_key`` (exact, then sport-root
      prefix), falling back to ``_match_sport_affinity`` on ``sport_category``;
    * a sport the reader stored nothing for reads as ``0.0`` — the implicit
      "Nah" of a reader who went through onboarding and did not pick it. It
      ranks exactly like an explicit Nah and, like it, excludes nothing.

    No new constants: ``HIGH_AFFINITY_BONUS`` / ``LOW_AFFINITY_PENALTY`` /
    ``NAH_AFFINITY_PENALTY`` at their existing thresholds.
    """
    if not ctx.sport_affinities:
        return 0.0, None
    if not _is_sports_candidate(sport_key, sport_category):
        return 0.0, None

    affinity: Optional[float] = None
    if sport_key:
        affinity = _lookup_sport_affinity(sport_key, ctx.sport_affinities)
    if affinity is None and sport_category:
        affinity = _match_sport_affinity(sport_category, ctx.sport_affinities)
    if affinity is None:
        # Sport not in user's affinities at all — implicit "Nah"
        affinity = 0.0

    if affinity >= HIGH_AFFINITY_THRESHOLD:
        return HIGH_AFFINITY_BONUS, f"sport_boost:{HIGH_AFFINITY_BONUS:.2f}"
    if affinity <= NAH_AFFINITY_THRESHOLD:
        return NAH_AFFINITY_PENALTY, f"sport_nah:{NAH_AFFINITY_PENALTY:.2f}"
    if affinity < LOW_AFFINITY_THRESHOLD:
        return LOW_AFFINITY_PENALTY, f"sport_suppress:{LOW_AFFINITY_PENALTY:.2f}"
    return 0.0, None


def _is_nah_term(bonus: float, reason: Optional[str]) -> bool:
    return bool(reason) and reason.startswith("sport_nah") and bonus < 0


def compute_sport_affinity_multiplier(
    ctx: Optional[PersonalizationContext],
    *,
    sport_key: Optional[str],
    sport_category: Optional[str] = None,
) -> PersonalizationResult:
    """The dial alone, as a clamped multiplier — for cards that carry no team
    pair, no outcomes and no swipe-token identity: concept cards (a UFC card,
    a Grand Prix) and golf tournaments. #1927.

    Rank-only by construction: ``admission_multiplier`` stays ``1.0`` because
    these card types have no admission floor to read it, and the caller applies
    ``multiplier`` to the card's ordering score and nothing else. A ``None``
    context, or a card whose sport identity the caller could not establish
    (``sport_key`` and ``sport_category`` both ``None``), is neutral — the
    caller names that limit rather than guessing a sport from a title.
    """
    if ctx is None:
        return PersonalizationResult()
    bonus, reason = sport_affinity_term(
        ctx, sport_key=sport_key, sport_category=sport_category
    )
    if not reason:
        return PersonalizationResult()
    multiplier = max(MIN_MULTIPLIER, min(MAX_MULTIPLIER, 1.0 + bonus))
    return PersonalizationResult(
        multiplier=multiplier,
        reasons=[reason],
        is_personalized=True,
        admission_multiplier=1.0,
        sport_nah=_is_nah_term(bonus, reason),
    )


def compute_event_multiplier(
    ctx: PersonalizationContext,
    home_team_id: Optional[int],
    away_team_id: Optional[int],
    sport_key: Optional[str],
    event_id: Optional[int] = None,
    home_score: Optional[int] = None,
    away_score: Optional[int] = None,
    feature_tokens: Optional[list[str]] = None,
) -> PersonalizationResult:
    """Compute personalization multiplier for a game event.

    Args:
        ctx: Pre-loaded user context
        home_team_id: Home team DB ID (from events.home_team_id)
        away_team_id: Away team DB ID (from events.away_team_id)
        sport_key: Sport key (e.g., "basketball_nba")
        event_id: Event ID for pin checking
        home_score: Current home score (for rival schadenfreude)
        away_score: Current away score (for rival schadenfreude)

    Returns:
        PersonalizationResult with multiplier and explanation reasons
    """
    if (
        not ctx.is_authenticated
        and not ctx.discover_category_affinities
        and not ctx.discover_feature_affinities
        and not ctx.recent_dismissed_feature_token_sets
    ):
        return PersonalizationResult()

    bonus = 0.0
    # The part of `bonus` that RANKS but may not decide eligibility: every
    # swipe-derived negative term (CERT-2676/2681) and the sport "Nah" term
    # (#1927). Subtracted back out of `admission_multiplier` below.
    rank_only_bonus = 0.0
    reasons = []
    sport_nah = False

    team_ids = [tid for tid in [home_team_id, away_team_id] if tid is not None]

    # #1927: does the reader have a standing relationship with either side? Read
    # off the SAME `relations` set the bonuses below read, in the same loop, so
    # the flag and the bonus can never disagree about what the reader follows.
    has_standing_team_relationship = False

    # --- Team relationship bonuses ---
    for team_id in team_ids:
        relations = ctx.team_relations.get(team_id, set())
        weight = ctx.team_weights.get(team_id, 1.0)

        if relations & STANDING_TEAM_RELATIONSHIPS:
            has_standing_team_relationship = True

        if "follow" in relations:
            team_bonus = FOLLOW_BONUS * weight
            bonus += team_bonus
            reasons.append(f"your_team:{team_bonus:.2f}")

        if "local" in relations:
            bonus += LOCAL_BONUS * weight
            reasons.append(f"local_team:{LOCAL_BONUS * weight:.2f}")

        if "alma_mater" in relations:
            bonus += ALMA_MATER_BONUS * weight
            reasons.append(f"alma_mater:{ALMA_MATER_BONUS * weight:.2f}")

        if "rival" in relations:
            # Check if the rival is losing (schadenfreude boost)
            rival_is_losing = False
            if home_score is not None and away_score is not None:
                if team_id == home_team_id and home_score < away_score:
                    rival_is_losing = True
                elif team_id == away_team_id and away_score < home_score:
                    rival_is_losing = True

            if rival_is_losing:
                bonus += RIVAL_LOSING_BONUS
                reasons.append(f"rival_losing:{RIVAL_LOSING_BONUS:.2f}")
            else:
                bonus += RIVAL_PLAYING_BONUS
                reasons.append(f"rival_playing:{RIVAL_PLAYING_BONUS:.2f}")

    # --- Sport affinity ---
    # The shared dial (`sport_affinity_term`): boost / suppress / Nah, with an
    # absent sport reading as implicit "Nah". #1927: the Nah term is RANK-ONLY
    # — held out of `admission_multiplier` exactly as the swipe terms below
    # are, so the gate in `routes/feed.py` reads a number that excludes nothing
    # the reader did not explicitly bar. "If it's wild" (`sport_suppress`)
    # stays inside the admission number: that control's meaning IS a higher
    # bar, and it is unchanged here.
    sport_bonus, sport_reason = sport_affinity_term(ctx, sport_key=sport_key)
    if sport_reason:
        bonus += sport_bonus
        reasons.append(sport_reason)
        if _is_nah_term(sport_bonus, sport_reason):
            sport_nah = True
            rank_only_bonus += sport_bonus

    category_bonus = _category_affinity_bonus(ctx, _category_from_sport_key(sport_key))
    if category_bonus:
        bonus += category_bonus
        reasons.append(_category_affinity_reason(category_bonus))
        # CERT-2676: a swipe-derived DOWNRANK is not an eligibility test. Held
        # aside here and added back in `admission_multiplier` below, so the
        # eighth swipe still ranks the category down hard and still leaves the
        # card admissible. Only the negative side is held aside — a positive
        # category affinity is a boost, and a boost that could not raise a card
        # past an admission floor would be a different bug.
        if category_bonus < 0:
            rank_only_bonus += category_bonus

    feature_bonus, feature_reason = _feature_affinity_bonus(ctx, feature_tokens)
    if feature_bonus:
        bonus += feature_bonus
        reasons.append(feature_reason)
        # CERT-2681: the SAME swipe writes this term. Eight dismissed football
        # matchups leave four shared `-0.12` feature affinities behind, and for
        # an "if it's wild" reader a base-98 card cleared the 55 bar at 68
        # without them and fell to 44 with them. A downrank does not decide
        # eligibility whatever the term is NAMED.
        rank_only_bonus += min(0.0, feature_bonus)

    semantic_bonus, semantic_reason = _semantic_dismiss_bonus(ctx, feature_tokens)
    if semantic_bonus:
        bonus += semantic_bonus
        reasons.append(semantic_reason)
        # CERT-2681, and this one is dismiss-derived by construction — it is a
        # penalty for RESEMBLING recent swipes. `min` rather than a bare add
        # only so the invariant holds if it ever learns a positive side.
        rank_only_bonus += min(0.0, semantic_bonus)

    # --- Minor pro league suppression ---
    # If the event is from a minor pro league (XFL, CFL, AHL, etc.) and
    # the user has no team or sport affinity match, suppress it.
    if sport_key and not reasons:
        league_class = get_league_class(sport_key)
        if league_class == "pro_minor":
            bonus += MINOR_PRO_PENALTY
            reasons.append(f"minor_pro:{MINOR_PRO_PENALTY:.2f}")

    # --- Pinned item bonus ---
    if event_id and event_id in ctx.pinned_event_ids:
        bonus += PINNED_BONUS
        reasons.append(f"pinned:{PINNED_BONUS:.2f}")

    # --- Clamp and return ---
    multiplier = max(MIN_MULTIPLIER, min(MAX_MULTIPLIER, 1.0 + bonus))
    admission_multiplier = max(
        MIN_MULTIPLIER, min(MAX_MULTIPLIER, 1.0 + bonus - rank_only_bonus)
    )

    return PersonalizationResult(
        multiplier=multiplier,
        reasons=reasons,
        is_personalized=bool(reasons),
        admission_multiplier=admission_multiplier,
        has_standing_team_relationship=has_standing_team_relationship,
        sport_nah=sport_nah,
    )


def compute_futures_multiplier(
    ctx: PersonalizationContext,
    sport_category: Optional[str],
    outcome_team_ids: list[int],
    futures_market_id: Optional[int] = None,
    sport_key: Optional[str] = None,
    outcome_names: Optional[list[str]] = None,
    feature_tokens: Optional[list[str]] = None,
) -> PersonalizationResult:
    """Compute personalization multiplier for a futures market.

    Futures personalization is simpler than events:
    - Check if any outcome team is a user favorite
    - Check sport affinity (direct sport_key lookup preferred over category substring)
    - Check if pinned
    - Check if outcome names match roster player names

    Args:
        ctx: Pre-loaded user context
        sport_category: LLM sport category (e.g., "basketball")
        outcome_team_ids: List of team_ids from FuturesOutcome records
        futures_market_id: Market ID for pin checking
        sport_key: Full sport key (e.g., "basketball_nba") for direct affinity lookup
        outcome_names: List of outcome names for roster player matching

    Returns:
        PersonalizationResult with multiplier and explanation reasons
    """
    if (
        not ctx.is_authenticated
        and not ctx.discover_category_affinities
        and not ctx.discover_feature_affinities
        and not ctx.recent_dismissed_feature_token_sets
    ):
        return PersonalizationResult()

    bonus = 0.0
    # Rank-only terms — the swipe-derived negatives (CERT-2676) and the sport
    # "Nah" term (#1927). Same accumulator, same subtraction as the event path.
    rank_only_bonus = 0.0
    reasons = []
    sport_nah = False

    # --- Check if any outcome team is a user favorite ---
    matched_follow = False
    matched_rival = False
    for team_id in outcome_team_ids:
        if team_id is None:
            continue
        relations = ctx.team_relations.get(team_id, set())
        weight = ctx.team_weights.get(team_id, 1.0)

        if "follow" in relations and not matched_follow:
            bonus += FOLLOW_BONUS * weight
            reasons.append(f"your_team_futures:{FOLLOW_BONUS * weight:.2f}")
            matched_follow = True

        if "rival" in relations and not matched_rival:
            bonus += RIVAL_PLAYING_BONUS
            reasons.append(f"rival_futures:{RIVAL_PLAYING_BONUS:.2f}")
            matched_rival = True

        if "alma_mater" in relations:
            bonus += ALMA_MATER_BONUS * weight
            reasons.append(f"alma_mater_futures:{ALMA_MATER_BONUS * weight:.2f}")

    # --- Roster player matching ---
    # Check if any outcome name contains a player from the user's followed teams
    if ctx.roster_player_names and outcome_names:
        for outcome_name in outcome_names:
            if not outcome_name:
                continue
            name_lower = outcome_name.lower()
            if any(player in name_lower for player in ctx.roster_player_names):
                bonus += ROSTER_PLAYER_BONUS
                reasons.append(f"roster_player:{ROSTER_PLAYER_BONUS:.2f}")
                break  # One match is enough

    # --- Sport affinity ---
    # The shared dial. It prefers the direct sport_key lookup over category
    # substring matching (split affinities: "americanfootball_nfl" returns the
    # NFL affinity, not the max of NFL + college football), and it is gated on
    # the candidate being a genuine sports card (Queue #255 Item 2) so a single
    # onboarding sport preference never touches politics/economics/tech. #1927:
    # its Nah term is rank-only — held out of the admission number below, so
    # the 15 and 55 bars in `feed.py` no longer read it.
    sport_bonus, sport_reason = sport_affinity_term(
        ctx, sport_key=sport_key, sport_category=sport_category
    )
    if sport_reason:
        bonus += sport_bonus
        reasons.append(sport_reason)
        if _is_nah_term(sport_bonus, sport_reason):
            sport_nah = True
            rank_only_bonus += sport_bonus

    category_bonus = _category_affinity_bonus(ctx, sport_category)
    if category_bonus:
        bonus += category_bonus
        reasons.append(_category_affinity_reason(category_bonus))
        # CERT-2676, futures side. Same rule, same reason: `feed.py` gates
        # futures on `personalized_score < 15` and on the low-affinity 55 bar.
        if category_bonus < 0:
            rank_only_bonus += category_bonus

    feature_bonus, feature_reason = _feature_affinity_bonus(ctx, feature_tokens)
    if feature_bonus:
        bonus += feature_bonus
        reasons.append(feature_reason)
        # CERT-2681, futures side — same term, same writer, same rule.
        rank_only_bonus += min(0.0, feature_bonus)

    semantic_bonus, semantic_reason = _semantic_dismiss_bonus(ctx, feature_tokens)
    if semantic_bonus:
        bonus += semantic_bonus
        reasons.append(semantic_reason)
        rank_only_bonus += min(0.0, semantic_bonus)

    # --- Pinned item bonus ---
    if futures_market_id and futures_market_id in ctx.pinned_futures_ids:
        bonus += PINNED_BONUS
        reasons.append(f"pinned:{PINNED_BONUS:.2f}")

    # --- Clamp and return ---
    multiplier = max(MIN_MULTIPLIER, min(MAX_MULTIPLIER, 1.0 + bonus))
    admission_multiplier = max(
        MIN_MULTIPLIER, min(MAX_MULTIPLIER, 1.0 + bonus - rank_only_bonus)
    )

    return PersonalizationResult(
        multiplier=multiplier,
        reasons=reasons,
        is_personalized=bool(reasons),
        admission_multiplier=admission_multiplier,
        sport_nah=sport_nah,
    )


def _match_sport_affinity(
    category: str,
    sport_affinities: dict[str, float],
) -> Optional[float]:
    """Match a futures sport category to the user's sport affinities.

    Futures use categories like "basketball", "football", "hockey"
    while sport_affinities use full keys like "basketball_nba",
    "americanfootball_nfl", etc.

    Returns the best-matching affinity value, or None.
    """
    if not category or not sport_affinities:
        return None

    category_lower = category.lower()

    # Direct match on category name within sport keys
    best_match = None
    for sport_key, affinity in sport_affinities.items():
        key_lower = sport_key.lower()

        # Check if category is a substring of the sport key
        # e.g., "basketball" in "basketball_nba"
        if category_lower in key_lower:
            if best_match is None or affinity > best_match:
                best_match = affinity

        # Handle special mappings
        # "football" could match "americanfootball_nfl" or "americanfootball_ncaaf"
        if category_lower == "football" and "football" in key_lower:
            if best_match is None or affinity > best_match:
                best_match = affinity

        # "hockey" matches "icehockey_nhl"
        if category_lower == "hockey" and "hockey" in key_lower:
            if best_match is None or affinity > best_match:
                best_match = affinity

        # "soccer" matches "soccer_epl", "soccer_usa_mls", etc.
        if category_lower == "soccer" and "soccer" in key_lower:
            if best_match is None or affinity > best_match:
                best_match = affinity

        # "mma" matches "mma_mixed_martial_arts"
        if category_lower == "mma" and "mma" in key_lower:
            if best_match is None or affinity > best_match:
                best_match = affinity

        # "esports" matches "esports_lol", "esports_csgo", etc.
        if category_lower == "esports" and "esports" in key_lower:
            if best_match is None or affinity > best_match:
                best_match = affinity

    if best_match is None:
        # ADDITIVE RETRY, never a re-interpretation. It is reached only when the
        # scan above matched NOTHING, so it can turn a miss into a match and can
        # never change a match the direct pass already made.
        #
        # The six clauses above are a hand-maintained approximation of one fact
        # `sport_keys.py` already holds canonically: the feed/LLM category
        # vocabulary and the sport-key vocabulary are different vocabularies.
        # `LLM_CATEGORY_TO_SPORT_PREFIX` is the map between them and is the
        # single source of truth, so read it rather than adding a seventh clause.
        #
        # CERT-3059's finding, and the reason this is not a guard-gap tidy: a
        # concept card declares `motorsports` (plural) while onboarding stores
        # `motorsport_formula1`, and `"motorsports" in "motorsport_formula1"` is
        # False on the trailing `s` alone. A reader who had explicitly LOVED F1
        # read as an implicit Nah — a score-60 F1 card served at 24 carrying
        # `sport_nah:-0.60`, a positive signal inverted into a penalty.
        #
        # Who NEWLY matches: of the sixteen entries in the map, only
        # `motorsports` can reach this line. `football`→`americanfootball` and
        # `hockey`→`icehockey` differ from their category but already match
        # directly (substring), and the other thirteen map a category to itself.
        # So this repairs F1 and moves nothing else — asserted in
        # `test_the_retry_moves_only_motorsports`.
        from app.utils.sport_keys import LLM_CATEGORY_TO_SPORT_PREFIX

        prefix = LLM_CATEGORY_TO_SPORT_PREFIX.get(category_lower)
        if prefix and prefix != category_lower:
            for sport_key, affinity in sport_affinities.items():
                if prefix in sport_key.lower():
                    if best_match is None or affinity > best_match:
                        best_match = affinity

    return best_match


#: The two vocabularies a Discover interaction's `category` can be written in,
#: and the map between them. CERT-2672's finding.
#:
#: An EVENT card reports the sport-key ROOT; a FUTURES card reports the LLM
#: category. Measured over 30 days of `discover_interactions` on 2026-09-12:
#:
#:     football | native | futures | 520      americanfootball | native | event | 151
#:     hockey   | native | futures | 470      americanfootball | web    | event |   4
#:     football | web    | futures | 132      basketball       | native | event |  10
#:
#: — the same sport arriving under two keys from two card types. `basketball`
#: agrees between the vocabularies, which is why the split was invisible: the
#: scorer canonicalises to the futures vocabulary (`americanfootball_nfl` ->
#: `football`), so every American-football and ice-hockey EVENT swipe has been
#: counted into a bucket the event scorer never looks up. On the specimen
#: #5453 was built from — Alex's own rows, 6 `americanfootball` swipes — the
#: multiplier came back `1.0`.
#:
#: The four pairs are DERIVED, not guessed: every sport-key root served in the
#: last 30 days, compared against the `llm_sport_category` vocabulary. The four
#: that differ are below; `test_the_alias_map_covers_every_root_that_disagrees`
#: re-derives the comparison so a new sport cannot join quietly.
DISCOVER_CATEGORY_ALIASES: dict[str, str] = {
    "americanfootball": "football",
    "icehockey": "hockey",
    "motorsport": "motorsports",
    "rugbyleague": "rugby",
    "rugbyunion": "rugby",
}


def canonical_discover_category(category: str | None) -> str | None:
    """THE ONE KEY a Discover category affinity is stored and looked up under.

    Every writer of a category key into an affinity rollup and every reader of
    one goes through here, which is the whole point: two spellings of one sport
    in one dictionary is a silent zero, not an error, and `.get(key, 0.0)` can
    never tell you it happened.

    Returns None for an absent or blank category so callers keep their existing
    "no category, no opinion" branch; it does NOT invent `"other"`.
    """
    if not category:
        return None
    key = str(category).strip().lower()
    if not key:
        return None
    return DISCOVER_CATEGORY_ALIASES.get(key, key)


def _category_from_sport_key(sport_key: str | None) -> str | None:
    if not sport_key:
        return None
    return canonical_discover_category(sport_key.split("_")[0])


def _category_affinity_bonus(ctx: PersonalizationContext, category: str | None) -> float:
    if not category or not ctx.discover_category_affinities:
        return 0.0
    normalized_category = canonical_discover_category(category)
    if not normalized_category:
        return 0.0
    value = ctx.discover_category_affinities.get(normalized_category, 0.0)
    if abs(value) < 0.01:
        return 0.0
    if value > 0:
        return min(CATEGORY_INTEREST_MAX_BONUS, value)

    floor = _category_dismiss_floor(ctx, normalized_category)
    if floor < CATEGORY_DISMISS_MAX_PENALTY:
        return floor
    return max(floor, value)


def _category_dismiss_floor(ctx: PersonalizationContext, category: str) -> float:
    n_negative = ctx.discover_category_negative_counts.get(category, 0)
    if n_negative >= 8:
        return CATEGORY_DISMISS_8_SWIPE_MAX_PENALTY
    if n_negative >= 5:
        return CATEGORY_DISMISS_5_SWIPE_MAX_PENALTY
    return CATEGORY_DISMISS_MAX_PENALTY


def _category_affinity_reason(value: float) -> str:
    if value > 0:
        return f"discover_interest:{value:.2f}"
    return f"discover_dismiss:{value:.2f}"


def _feature_affinity_bonus(
    ctx: PersonalizationContext,
    feature_tokens: Optional[list[str]],
) -> tuple[float, str]:
    """Return a small bounded adjustment from recent swipe-derived features."""
    if not feature_tokens or not ctx.discover_feature_affinities:
        return 0.0, ""

    matches = [
        (token, ctx.discover_feature_affinities.get(token, 0.0))
        for token in feature_tokens
    ]
    matches = [(token, value) for token, value in matches if abs(value) >= 0.01]
    if not matches:
        return 0.0, ""

    total = max(
        FEATURE_DISLIKE_MAX_PENALTY,
        min(FEATURE_INTEREST_MAX_BONUS, sum(value for _, value in matches)),
    )
    strongest_token, _ = max(matches, key=lambda pair: abs(pair[1]))
    if total > 0:
        return total, f"discover_feature_interest:{strongest_token}:{total:.2f}"
    return total, f"discover_feature_dislike:{strongest_token}:{total:.2f}"


_SEMANTIC_DISMISS_IGNORED_PREFIXES = (
    "category:",
    "type:",
    "archetype:",
    "format:",
)


def _semantic_dismiss_bonus(
    ctx: PersonalizationContext,
    feature_tokens: Optional[list[str]],
) -> tuple[float, str]:
    """Return a soft penalty when a card resembles recent dismisses."""
    if not feature_tokens or not ctx.recent_dismissed_feature_token_sets:
        return 0.0, ""

    candidate = _semantic_dismiss_token_set(feature_tokens)
    if not candidate:
        return 0.0, ""

    best_similarity = 0.0
    for dismissed_tokens in ctx.recent_dismissed_feature_token_sets[:50]:
        dismissed = _semantic_dismiss_token_set(dismissed_tokens)
        if not dismissed:
            continue
        union = candidate | dismissed
        if not union:
            continue
        similarity = len(candidate & dismissed) / len(union)
        if similarity > best_similarity:
            best_similarity = similarity

    if best_similarity > SEMANTIC_DISMISS_SIMILARITY_THRESHOLD:
        return (
            SEMANTIC_DISMISS_PENALTY,
            f"semantic_dismiss:{SEMANTIC_DISMISS_PENALTY:.2f}:{best_similarity:.2f}",
        )
    return 0.0, ""


def _semantic_dismiss_token_set(tokens) -> set[str]:
    return {
        str(token)
        for token in tokens
        if token and not str(token).startswith(_SEMANTIC_DISMISS_IGNORED_PREFIXES)
    }


def followed_sport_categories(
    sport_affinities: dict[str, float] | None,
    *,
    threshold: float = HIGH_AFFINITY_THRESHOLD,
) -> set[str]:
    """The LLM sport CATEGORIES the viewer has positively opted into.

    ux/1070 item 1. Everywhere else in this module an affinity is a dial — it
    scales a score up or down and nothing is ever excluded by it. My Stuff is
    the one surface where the question is not "how much" but "is this yours at
    all", so it needs a boolean read of the same dial, in one place, rather than
    each caller picking its own cut.

    The cut is `HIGH_AFFINITY_THRESHOLD`, the value this module already calls a
    positive signal: onboarding's four steps are 1.0 "love it", 0.3
    "sometimes", 0.1 "if wild", 0.0 "nah", so this admits "love it" and nothing
    else. A page that promises only what you follow may not fill itself with
    what you said you'd watch if it got wild.

    Keys are affinity keys as onboarding writes them (`mma_mixed_martial_arts`,
    `golf_pga`, `tennis_atp_us_open`, `basketball_nba`, …) and are resolved to
    categories through `SPORT_PREFIX_TO_LLM_CATEGORY` — the same map the rest of
    the codebase reads a sport key's category from. Non-sport affinity keys
    (`tech`, `politics`, `culture`, …) have no sport prefix and drop out, which
    is correct: they are Discover interests, not sports you follow.
    """
    from app.utils.sport_keys import SPORT_PREFIX_TO_LLM_CATEGORY

    followed: set[str] = set()
    for affinity_key, value in (sport_affinities or {}).items():
        try:
            if float(value) < threshold:
                continue
        except (TypeError, ValueError):
            continue
        root = str(affinity_key).split("_")[0].lower()
        category = SPORT_PREFIX_TO_LLM_CATEGORY.get(root)
        if category:
            followed.add(category)
    return followed


#: How far ahead a followed sport's markets count as "what is on" (ux/1070 item
#: 5). Two weeks: long enough to hold the tournament that starts this week and
#: the one after it, short enough that a golf follow is never the 2027 Ryder Cup.
MY_STUFF_FOLLOW_WINDOW_DAYS = 14

#: Tier 3 is the AWARDS tier. Kalshi files the PGA's FILM awards under
#: `llm_sport_category = "golf"` ("PGA Award for Best Animated Theatrical Motion
#: Picture?"), so a golf follow that admitted tier 3 would put the
#: Oscars-adjacent ones on a golf fan's page.
_MY_STUFF_AWARD_TIER = 3


#: A field needs more entrants than a match has sides. Below this a "field" is
#: either a two-sided matchup or — for six of the eighteen in-window golf markets
#: measured on 2026-09-04 — an empty shell with no outcomes at all, which renders
#: as a card with nothing on it.
_MY_STUFF_MIN_FIELD_OUTCOMES = 3

#: How old a PRICE POLL may be and still be "what is on this week".
#:
#: MEASURED, not chosen. On production 2026-09-04 the markets this section admits
#: split into two populations with nothing between them: the live ones were
#: polled 0.0h ago (the DataGolf Omega European Masters grid) and 5.3–5.7h ago
#: (the Polymarket US Open Winner fields), and the dead ones 92.9h, 237.4–239.9h,
#: 656.2h and 1023.3h ago. No market anywhere between 6h and 92h, so the cut is
#: not knife-edge and a late poll cannot flap a card in and out.
#:
#: 48h sits in that gap with room on both sides: a source that refreshes at least
#: every two days qualifies, and the 10-day-old US Open bracket does not.
#:
#: 🔴 WHAT THE AGE IS MEASURED **OF** IS PART OF THE CONSTANT (CERT-949). The
#: caller must pass the newest PRICE-POLL stamp — `MAX(FuturesOutcome.
#: last_updated)`, carried to the feed as `price_polled_at`. It first passed
#: `FuturesMarket.updated_at`, which is `onupdate` on any write, and the
#: six-hourly hook enricher bumps it while touching no price. The two columns
#: agreeing to within 0.4h across that day's in-window population did NOT license
#: the swap, and that is the lesson worth keeping: the enricher only rewrites
#: markets whose hooks have gone stale, so a population sampled at one moment
#: cannot show you the rows it is about to make look fresh.
MY_STUFF_MAX_PRICE_AGE_HOURS = 48


def my_stuff_admits_followed_sport(
    *,
    category: str | None,
    market_tier: int | None,
    resolution_date: datetime | None,
    followed_categories: set[str],
    now: datetime,
    name: str | None = None,
    outcome_count: int = 0,
    priced_at: datetime | None = None,
    window_days: int = MY_STUFF_FOLLOW_WINDOW_DAYS,
    max_price_age_hours: int = MY_STUFF_MAX_PRICE_AGE_HOURS,
) -> bool:
    """Does a followed SPORT admit this futures market to My Stuff on its own?

    ux/1070 item 5. My Stuff's futures half admits a market only when it touches
    one of the viewer's TEAMS, so a sport played by individuals can never reach
    it: golf and tennis have no team to match on. Alex follows PGA golf at 1.0
    and this week the site holds a whole tournament grid — Winner, Top 5, Top
    10, Top 20, Make the Cut — and his My Stuff could show none of it
    (2026-09-04).

    So a followed sport admits its own markets, bounded four ways, because
    "everything in golf" is a different page:

      * the sport must be FOLLOWED — `followed_categories` is the caller's,
        already narrowed to the sports that have no team dimension, so this
        never loosens the team-match rule for baseball or football;
      * the market must resolve inside the window — this is "what is on this
        week", not the 2027 Ryder Cup — and an undated market is NOT admitted,
        because a missing date is not evidence of imminence;
      * awards are excluded (`_MY_STUFF_AWARD_TIER`);
      * the market must be a FIELD, not one match — see below;
      * the price must be FRESH — see below.

    ═══ WHY THE FIELD BOUND IS THE LOAD-BEARING ONE ═══

    The first three bounds admit 4,039 markets to a page for someone who follows
    golf and tennis (production, 2026-09-04), and 3,802 of them are two-sided
    match props: "Set 1 Winner: Stolarik vs Januchowski", over and over, from the
    ITF satellite circuit. That page is worse than the one this whole queue is
    fixing. So a followed sport admits a FIELD — a question about who, out of
    everyone, does a thing — and never a question about one match:

      * `outcome_count` at least `_MY_STUFF_MIN_FIELD_OUTCOMES`, which also drops
        the empty shells (the "DP World Tour: European Masters" grid duplicates
        the Omega European Masters one and carries zero outcomes);
      * the name must not name two participants. A market about one match IS the
        game archetype — two participants, two numbers, a date — and belongs with
        the games, which is ux/1070 item 2's ruling applied to the other half of
        the page. The count alone does not settle it: a per-match correct-score
        market carries 14 to 18 outcomes and is still one match.

    Measured together on the in-window population: golf 18 → 12 (the Omega
    European Masters and Simmons Bank Open grids entire — Winner, Top 5, Top 10,
    Top 20, Make the Cut — which is exactly what Alex asked for), tennis 4,021 →
    11 (both US Open singles winners and the four To-Reach rounds per draw).

    ═══ AND THE PRICE HAS TO BE FROM THIS WEEK TOO ═══

    Those 23 were measured again for FRESHNESS and 11 of them were not current.
    Eight "US Open 2026: To Reach the Quarterfinals" style fields had not been
    polled in ten days — during the tournament, so their brackets describe a draw
    whose players have since been knocked out. "Scottie Scheffler: Next
    Tournament Win" was 43 days old and had never moved. "Who will attend the US
    Open Finals?" was 27 days old. A "First Round Leader" market, four days old,
    on a tournament in its third round.

    Nearly half the section would have been numbers that are no longer true, on a
    page headed "what is on this week", which is a worse page than the one this
    queue set out to fix and is the reliability bar rather than a nicety. So
    `priced_at` — the newest outcome PRICE POLL on the market,
    `MAX(FuturesOutcome.last_updated)` — must be inside `max_price_age_hours`,
    and an unpriced market is not admitted.

    `priced_at` IS NOT `FuturesMarket.updated_at`, and the difference is the
    whole bound: see the note on `MY_STUFF_MAX_PRICE_AGE_HOURS` (CERT-949). A
    caller with only a market-row timestamp to hand should pass `None` and show
    nothing rather than pass the wrong clock — absent evidence excludes, which is
    what every other bound in this function does too.

    Freshness is checked LAST because it is the bound most likely to change
    underneath us: lane1b's series-discovery ingest (#2927) is what makes the
    stale Kalshi rows current, and when it lands these cards start appearing
    without this function changing.

    `now` and `resolution_date` must agree about tzinfo; callers normalise with
    `_utc` before calling, because a naive/aware compare raises rather than
    answering the question.
    """
    from app.utils.event_tennis import is_matchup_market

    if not category:
        return False
    if category.strip().lower() not in followed_categories:
        return False
    if market_tier == _MY_STUFF_AWARD_TIER:
        return False
    if outcome_count < _MY_STUFF_MIN_FIELD_OUTCOMES:
        return False
    # Sport-agnostic despite where it lives: the regex is "vs / v. / def. /
    # beats", which names two participants in any sport. Shared rather than
    # copied so a widening lands on both callers at once.
    if is_matchup_market(name):
        return False
    if resolution_date is None:
        return False
    if not (now <= resolution_date <= now + timedelta(days=window_days)):
        return False
    # A price we have never captured is not a fresh price. Same direction as
    # every other bound here: absent evidence excludes.
    if priced_at is None:
        return False
    return now - priced_at <= timedelta(hours=max_price_age_hours)


def _lookup_sport_affinity(
    sport_key: str,
    sport_affinities: dict[str, float],
) -> Optional[float]:
    """Look up the user's affinity for a sport key.

    Tries exact match first (fast path for common cases like "basketball_nba").
    Falls back to prefix matching: "icehockey_sweden_allsvenskan" shares the
    "icehockey_" prefix with "icehockey_nhl", so the user's NHL affinity
    applies to all hockey leagues. Same for "cricket_ipl" matching
    "cricket_test_match", etc.

    Returns the best (max) affinity among matching keys, or None.
    """
    # Exact match (covers most cases)
    exact = sport_affinities.get(sport_key)
    if exact is not None:
        return exact

    # Prefix match: extract the sport root (e.g., "icehockey" from
    # "icehockey_sweden_allsvenskan") and find any stored affinity key
    # that shares the same root.
    root = sport_key.split("_")[0]
    if not root:
        return None

    best = None
    for affinity_key, value in sport_affinities.items():
        if affinity_key.startswith(root + "_") or affinity_key == root:
            if best is None or value > best:
                best = value
    return best


_SPLIT_SPORT_LEAGUE_GROUPS: dict[str, tuple[tuple[str, ...], ...]] = {
    "football": (
        ("americanfootball_nfl", "nfl"),
        ("americanfootball_ncaaf", "college_football"),
    ),
    "americanfootball": (
        ("americanfootball_nfl", "nfl"),
        ("americanfootball_ncaaf", "college_football"),
    ),
    "basketball": (
        ("basketball_nba", "nba"),
        ("basketball_ncaab", "basketball_wncaab", "college_basketball"),
    ),
    "golf": (
        (
            "golf_pga",
            "golf_masters_tournament_winner",
            "golf_pga_championship_winner",
            "golf_the_open_championship_winner",
            "golf_us_open_winner",
        ),
        ("golf_dp_world",),
        ("golf_lpga",),
        ("golf_liv",),
    ),
}


def _all_split_leagues_hidden(
    split_name: str,
    sport_affinities: dict[str, float],
) -> bool:
    """True iff every league group of a split sport has at least one set key and all set keys are Hide."""
    groups = _SPLIT_SPORT_LEAGUE_GROUPS.get(split_name)
    if not groups:
        return False
    for group_keys in groups:
        present = [sport_affinities[k] for k in group_keys if k in sport_affinities]
        if not present:
            return False
        if not all(is_hide_affinity_value(v) for v in present):
            return False
    return True


def is_sport_hidden(
    ctx: Optional[PersonalizationContext],
    *,
    sport_key: Optional[str] = None,
    sport_category: Optional[str] = None,
) -> bool:
    """True iff the reader explicitly chose ``Hide`` (``-1.0``) for this sport/category.

    Never fires for anonymous readers, unset sports, or legacy ``0.0`` ("Nah").
    When a card names only a broad sport category with multiple reader leagues
    (``football``, ``basketball``, ``golf``) — or an unmapped key under those
    roots — it hides ONLY when every league of that sport is hidden.
    """
    if ctx is None or not ctx.sport_affinities:
        return False
    if not any(is_hide_affinity_value(v) for v in ctx.sport_affinities.values()):
        return False

    if sport_key:
        exact = ctx.sport_affinities.get(sport_key)
        if exact is not None:
            return is_hide_affinity_value(exact)
        root = sport_key.split("_")[0].strip().lower()
        if root in _SPLIT_SPORT_LEAGUE_GROUPS:
            return _all_split_leagues_hidden(root, ctx.sport_affinities)
        affinity = _lookup_sport_affinity(sport_key, ctx.sport_affinities)
        return is_hide_affinity_value(affinity)

    if sport_category:
        cat_lower = sport_category.strip().lower()
        if cat_lower in _SPLIT_SPORT_LEAGUE_GROUPS:
            return _all_split_leagues_hidden(cat_lower, ctx.sport_affinities)
        if cat_lower in ctx.sport_affinities:
            return is_hide_affinity_value(ctx.sport_affinities[cat_lower])
        affinity = _match_sport_affinity(sport_category, ctx.sport_affinities)
        return is_hide_affinity_value(affinity)

    return False


def _item_team_ids(item: dict[str, Any]) -> set[int]:
    data = item.get("data") or {}
    out: set[int] = set()
    for raw in (
        item.get("_home_team_id"),
        item.get("_away_team_id"),
        item.get("_team_id"),
        item.get("home_team_id"),
        item.get("away_team_id"),
        item.get("team_id"),
        data.get("home_team_id"),
        data.get("away_team_id"),
        data.get("team_id"),
        (data.get("home_team_data") or {}).get("id")
        if isinstance(data.get("home_team_data"), dict)
        else None,
        (data.get("away_team_data") or {}).get("id")
        if isinstance(data.get("away_team_data"), dict)
        else None,
    ):
        if isinstance(raw, int) and not isinstance(raw, bool):
            out.add(raw)
    return out


def _is_item_pinned(item: dict[str, Any], ctx: PersonalizationContext) -> bool:
    data = item.get("data") or {}
    item_type = item.get("type")
    if item_type == "event":
        eid = data.get("id") or item.get("event_id") or item.get("id")
        return isinstance(eid, int) and eid in ctx.pinned_event_ids
    if item_type == "futures":
        fid = data.get("id") or item.get("futures_market_id") or item.get("id")
        return isinstance(fid, int) and fid in ctx.pinned_futures_ids
    return False


def filter_hidden_sport_items(
    items: list[dict[str, Any]],
    *,
    ctx: Optional[PersonalizationContext],
    sport_identity_fn: Any = None,
) -> tuple[list[dict[str, Any]], int]:
    """Filter Discover candidates whose sport is set to ``Hide``, keeping followed-team and pinned cards."""
    if ctx is None or not ctx.sport_affinities:
        return list(items), 0
    if not any(is_hide_affinity_value(v) for v in ctx.sport_affinities.values()):
        return list(items), 0

    followed = followed_team_ids_from_ctx(ctx)
    kept: list[dict[str, Any]] = []
    hidden_count = 0
    for item in items:
        if _is_item_pinned(item, ctx):
            kept.append(item)
            continue
        if followed and (_item_team_ids(item) & followed):
            kept.append(item)
            continue

        data = item.get("data") or {}
        sport_key: Optional[str] = None
        sport_category: Optional[str] = None
        if sport_identity_fn is not None:
            sport_key, sport_category = sport_identity_fn(item)
        if not sport_key:
            raw_sk = data.get("sport") or data.get("sport_key") or item.get("sport_key")
            if isinstance(raw_sk, str) and raw_sk:
                sport_key = raw_sk
        if not sport_category:
            raw_cat = (
                data.get("llm_sport_category")
                or data.get("sport_category")
                or data.get("category")
                or item.get("sport_category")
            )
            if isinstance(raw_cat, str) and raw_cat:
                sport_category = raw_cat

        if is_sport_hidden(ctx, sport_key=sport_key, sport_category=sport_category):
            hidden_count += 1
            continue
        kept.append(item)
    return kept, hidden_count

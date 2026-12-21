"""Pure, zero-DB, zero-PII global behavioral taste aggregator (#16311).

Combines three anonymized player-feedback streams into a calibrated,
Empirical-Bayes-shrunk :class:`BehavioralTasteProfile` per item:

1. **In-game card thumbs & 5 structured down-reasons** (``guess_card_ratings``):
   separates interest/subject penalties (``not_interesting``, ``too_obvious``,
   ``unknown_subject``) from fixable wording/calibration penalties
   (``confusing``, ``too_hard``).
2. **Discover crowd interactions** (likes, pins, detail clicks, dismisses,
   impressions): bounded Empirical-Bayes smoothing so low-impression items
   shrink safely to neutral ``0.5`` instead of amplifying a single click.
3. **Taste Arena pairwise duels** (``surface="taste_arena_duel"``, #16310):
   pairwise wins/losses/ties, ``great``/``keep``/``dull``/``drop`` verdict tags,
   optional micro-tags, and consensus weight, paired with a dependency-free
   damped MM Bradley-Terry solver (:func:`fit_bradley_terry_scores`).

All functions in this module are pure, deterministic, free of database or
network access, and never accept or emit user identifiers or PII.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Optional, Sequence

# --- Constants ---

NEUTRAL_SCORE = 0.5
TASTE_PRIOR_STRENGTH = 12.0
STREAM_PRIOR_STRENGTH = 12.0
CONFIDENCE_HALF_LIFE = 15.0
LOW_SAMPLE_N_EFF = 5.0
HIGH_RESONANCE_MIN_N_EFF = 8.0
HIGH_RESONANCE_TASTE_THRESHOLD = 0.72
HIGH_RESONANCE_INTEREST_THRESHOLD = 0.70

DEFAULT_MAX_RANK_DELTA = 0.15
MAX_CONSENSUS_WEIGHT = 5.0

# Down-reason weights separating interest vs craft.
INTEREST_DOWN_WEIGHTS: dict[str, float] = {
    "not_interesting": 1.0,
    "unknown_subject": 0.90,
    "too_obvious": 0.85,
}
CRAFT_DOWN_WEIGHTS: dict[str, float] = {
    "confusing": 1.0,
    "too_hard": 0.80,
}
UNATTRIBUTED_DOWN_SPLIT_WEIGHT = 0.5

# Discover interaction weights.
DISCOVER_LIKE_WEIGHT = 1.0
DISCOVER_PIN_WEIGHT = 1.25
DISCOVER_DETAIL_CLICK_WEIGHT = 0.35
DISCOVER_DISMISS_WEIGHT = 1.0
DISCOVER_PASSIVE_SKIP_WEIGHT = 0.02

# Arena verdict tag weights (each pair sums to 1.0 per tag).
ARENA_TAG_POS_WEIGHTS: dict[str, float] = {
    "great": 1.0,
    "keep": 0.65,
    "dull": 0.15,
    "drop": 0.0,
}

# Arena stream blend weights.
ARENA_DUEL_STREAM_WEIGHT = 1.0
ARENA_TAG_STREAM_WEIGHT = 1.0

# Valid pairwise duel outcomes aligned with Taste Arena (#16310).
VALID_DUEL_OUTCOMES: frozenset[str] = frozenset(
    {"a_better", "b_better", "both_great", "both_dull", "tie"}
)

# Bradley-Terry damped MM defaults.
BT_PRIOR_STRENGTH = 1.0
BT_MAX_ITER = 1000
BT_TOL = 1e-11
BT_DAMPING = 0.85
BT_LOG_BOUND = 12.0

# Flag thresholds.
FLAG_MIN_REASON_COUNT = 2
FLAG_MIN_REASON_SHARE = 0.25
FLAG_MIN_ARENA_DULL_DROP_COUNT = 2
FLAG_MIN_ARENA_DULL_DROP_SHARE = 0.35
FLAG_MIN_DISCOVER_DISMISS_COUNT = 5
FLAG_MIN_DISCOVER_DISMISS_RATE = 0.30

# Canonical stream weights when pooling into overall taste_score.
CARD_STREAM_WEIGHT = 1.0
DISCOVER_STREAM_WEIGHT = 1.0
ARENA_STREAM_WEIGHT = 1.0

# Keys explicitly forbidden in any exported dict (defense in depth).
_FORBIDDEN_OUTPUT_KEYS: frozenset[str] = frozenset(
    {
        "user_id",
        "uid",
        "email",
        "ip",
        "ip_address",
        "session_id",
        "device_id",
        "handle",
        "username",
        "author_id",
        "voter_id",
        "rater_id",
    }
)


# --- Internal sanitization helpers ---


def _non_neg_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(parsed) or parsed <= 0:
        return 0
    return int(parsed)


def _non_neg_float(value: Any, *, max_value: float = 1e9) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(parsed) or parsed <= 0.0:
        return 0.0
    return min(parsed, max_value)


def _finite_float(value: float, fallback: float = 0.0) -> float:
    parsed = float(value)
    return parsed if math.isfinite(parsed) else fallback


def _clamp01(value: float) -> float:
    if not math.isfinite(value):
        return NEUTRAL_SCORE
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return float(value)


def _beta_shrink(pos: float, neg: float, prior_strength: float) -> float:
    """Beta-Binomial Empirical-Bayes posterior mean around neutral 0.5."""
    safe_pos = max(0.0, _finite_float(pos, 0.0))
    safe_neg = max(0.0, _finite_float(neg, 0.0))
    safe_prior = max(1e-9, _finite_float(prior_strength, TASTE_PRIOR_STRENGTH))
    half_prior = 0.5 * safe_prior
    denom = safe_pos + safe_neg + safe_prior
    return _clamp01((safe_pos + half_prior) / denom)


def _confidence_from_n_eff(
    n_eff: float,
    half_life: float = CONFIDENCE_HALF_LIFE,
) -> float:
    """Strictly monotonic map from effective sample size n_eff -> [0, 1)."""
    safe_n = max(0.0, _finite_float(n_eff, 0.0))
    if safe_n == 0.0:
        return 0.0
    safe_half = max(1e-9, _finite_float(half_life, CONFIDENCE_HALF_LIFE))
    return _clamp01(safe_n / (safe_n + safe_half))


# --- Input dataclasses (strictly aggregate, zero PII) ---


@dataclass(frozen=True)
class GameCardRatingCounts:
    """Aggregate thumbs and 5 down-reason counts for a single game card."""

    up: int = 0
    down: int = 0
    unknown_subject: int = 0
    too_hard: int = 0
    too_obvious: int = 0
    confusing: int = 0
    not_interesting: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "up", _non_neg_int(self.up))
        object.__setattr__(self, "down", _non_neg_int(self.down))
        object.__setattr__(self, "unknown_subject", _non_neg_int(self.unknown_subject))
        object.__setattr__(self, "too_hard", _non_neg_int(self.too_hard))
        object.__setattr__(self, "too_obvious", _non_neg_int(self.too_obvious))
        object.__setattr__(self, "confusing", _non_neg_int(self.confusing))
        object.__setattr__(self, "not_interesting", _non_neg_int(self.not_interesting))

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "GameCardRatingCounts":
        """Build from a DB/export mapping accepting either short or DB column names.

        Unknown keys (including any user identifiers) are ignored.
        """
        return cls(
            up=row.get("up", row.get("card_up", 0)),
            down=row.get("down", row.get("card_down", 0)),
            unknown_subject=row.get(
                "unknown_subject", row.get("down_unknown_subject", 0)
            ),
            too_hard=row.get("too_hard", row.get("down_too_hard", 0)),
            too_obvious=row.get("too_obvious", row.get("down_too_obvious", 0)),
            confusing=row.get("confusing", row.get("down_confusing", 0)),
            not_interesting=row.get(
                "not_interesting", row.get("down_not_interesting", 0)
            ),
        )

    @property
    def reason_total(self) -> int:
        return (
            self.unknown_subject
            + self.too_hard
            + self.too_obvious
            + self.confusing
            + self.not_interesting
        )

    @property
    def effective_down(self) -> int:
        # Preserve multi-select rows where down >= 1 while rescuing rows that
        # only populated reason counters with down == 0.
        if self.down > 0:
            return self.down
        return self.reason_total

    @property
    def interest_reason_total(self) -> int:
        return self.not_interesting + self.unknown_subject + self.too_obvious

    @property
    def craft_reason_total(self) -> int:
        return self.confusing + self.too_hard

    @property
    def unattributed_down(self) -> int:
        return max(0, self.effective_down - self.reason_total)


@dataclass(frozen=True)
class DiscoverInteractionCounts:
    """Aggregate crowd interaction counts for a Discover market or story."""

    likes: int = 0
    pins: int = 0
    dismisses: int = 0
    detail_clicks: int = 0
    impressions: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "likes", _non_neg_int(self.likes))
        object.__setattr__(self, "pins", _non_neg_int(self.pins))
        object.__setattr__(self, "dismisses", _non_neg_int(self.dismisses))
        object.__setattr__(self, "detail_clicks", _non_neg_int(self.detail_clicks))
        object.__setattr__(self, "impressions", _non_neg_int(self.impressions))

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "DiscoverInteractionCounts":
        """Build from an aggregate mapping, ignoring unknown/PII keys."""
        return cls(
            likes=row.get("likes", 0),
            pins=row.get("pins", 0),
            dismisses=row.get("dismisses", 0),
            detail_clicks=row.get("detail_clicks", 0),
            impressions=row.get("impressions", 0),
        )


@dataclass(frozen=True)
class ArenaDuelCounts:
    """Aggregate Taste Arena pairwise duel counts and verdict tags."""

    wins: int = 0
    losses: int = 0
    ties: int = 0
    great_tags: int = 0
    keep_tags: int = 0
    dull_tags: int = 0
    drop_tags: int = 0
    consensus_weight: float = 1.0
    confusing_wording_tags: int = 0
    too_niche_tags: int = 0
    too_obvious_tags: int = 0
    forced_pairing_tags: int = 0
    stale_odds_tags: int = 0
    bradley_terry_score: Optional[float] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "wins", _non_neg_int(self.wins))
        object.__setattr__(self, "losses", _non_neg_int(self.losses))
        object.__setattr__(self, "ties", _non_neg_int(self.ties))
        object.__setattr__(self, "great_tags", _non_neg_int(self.great_tags))
        object.__setattr__(self, "keep_tags", _non_neg_int(self.keep_tags))
        object.__setattr__(self, "dull_tags", _non_neg_int(self.dull_tags))
        object.__setattr__(self, "drop_tags", _non_neg_int(self.drop_tags))
        object.__setattr__(
            self,
            "consensus_weight",
            _non_neg_float(self.consensus_weight, max_value=MAX_CONSENSUS_WEIGHT),
        )
        object.__setattr__(
            self, "confusing_wording_tags", _non_neg_int(self.confusing_wording_tags)
        )
        object.__setattr__(self, "too_niche_tags", _non_neg_int(self.too_niche_tags))
        object.__setattr__(self, "too_obvious_tags", _non_neg_int(self.too_obvious_tags))
        object.__setattr__(
            self, "forced_pairing_tags", _non_neg_int(self.forced_pairing_tags)
        )
        object.__setattr__(self, "stale_odds_tags", _non_neg_int(self.stale_odds_tags))
        bt = self.bradley_terry_score
        if bt is not None:
            if isinstance(bt, bool):
                bt = None
            else:
                try:
                    bt_f = float(bt)
                except (TypeError, ValueError):
                    bt = None
                else:
                    bt = _clamp01(bt_f) if math.isfinite(bt_f) else None
        object.__setattr__(self, "bradley_terry_score", bt)

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "ArenaDuelCounts":
        """Build from an aggregate mapping, ignoring unknown/PII keys."""
        return cls(
            wins=row.get("wins", 0),
            losses=row.get("losses", 0),
            ties=row.get("ties", 0),
            great_tags=row.get("great_tags", 0),
            keep_tags=row.get("keep_tags", 0),
            dull_tags=row.get("dull_tags", 0),
            drop_tags=row.get("drop_tags", 0),
            consensus_weight=row.get("consensus_weight", 1.0),
            confusing_wording_tags=row.get("confusing_wording_tags", 0),
            too_niche_tags=row.get("too_niche_tags", 0),
            too_obvious_tags=row.get("too_obvious_tags", 0),
            forced_pairing_tags=row.get("forced_pairing_tags", 0),
            stale_odds_tags=row.get("stale_odds_tags", 0),
            bradley_terry_score=row.get("bradley_terry_score"),
        )

    @property
    def duel_total(self) -> int:
        return self.wins + self.losses + self.ties

    @property
    def verdict_tag_total(self) -> int:
        return self.great_tags + self.keep_tags + self.dull_tags + self.drop_tags


@dataclass(frozen=True)
class ArenaDuelEdge:
    """One anonymized pairwise duel observation between two item keys."""

    item_a: str
    item_b: str
    outcome: str
    weight: float = 1.0

    def __post_init__(self) -> None:
        item_a = str(self.item_a or "").strip()
        item_b = str(self.item_b or "").strip()
        outcome = str(self.outcome or "").strip().lower()
        if not item_a or not item_b:
            raise ValueError("ArenaDuelEdge requires non-empty item_a and item_b")
        if outcome not in VALID_DUEL_OUTCOMES:
            raise ValueError(
                f"Invalid duel outcome {outcome!r}; expected one of {sorted(VALID_DUEL_OUTCOMES)}"
            )
        if isinstance(self.weight, bool):
            raise ValueError("ArenaDuelEdge weight must be a finite non-negative number")
        w = float(self.weight)
        if not math.isfinite(w) or w < 0.0:
            raise ValueError(
                f"ArenaDuelEdge weight must be finite and non-negative, got {self.weight!r}"
            )
        object.__setattr__(self, "item_a", item_a)
        object.__setattr__(self, "item_b", item_b)
        object.__setattr__(self, "outcome", outcome)
        object.__setattr__(self, "weight", w)


# --- Bradley-Terry pairwise duel solver (pure Python, damped MM) ---


def fit_bradley_terry_scores(
    edges: Sequence[ArenaDuelEdge],
    *,
    prior_strength: float = BT_PRIOR_STRENGTH,
    max_iter: int = BT_MAX_ITER,
    tol: float = BT_TOL,
    damping: float = BT_DAMPING,
) -> dict[str, float]:
    """Fit regularized Bradley-Terry strength probabilities via damped MM iteration.

    Each item is anchored against a virtual unit-strength opponent with
    ``alpha = prior_strength / 2`` wins and ``alpha`` losses, guaranteeing:
    - Existence and uniqueness even for disconnected or undefeated graphs.
    - Exact neutral score ``0.5`` for isolated or symmetrically tied nodes.
    - Exact mirror symmetry under swapping ``(item_a, item_b)`` and flipping
      ``a_better`` <-> ``b_better``.
    - Deterministic results independent of input edge order.

    Returns ``{item_key: score}`` where ``score = p_i / (p_i + 1.0)`` lies in
    ``(0, 1)`` (estimated win probability against a neutral baseline item).
    """
    if not edges:
        return {}
    safe_prior = max(1e-6, _finite_float(prior_strength, BT_PRIOR_STRENGTH))
    alpha = 0.5 * safe_prior
    safe_damping = min(1.0, max(0.05, _finite_float(damping, BT_DAMPING)))
    safe_max_iter = max(1, int(max_iter))
    safe_tol = max(1e-12, _finite_float(tol, BT_TOL))

    nodes_set: set[str] = set()
    wins: dict[str, float] = {}
    pair_totals: dict[str, dict[str, float]] = {}

    for edge in edges:
        a = edge.item_a
        b = edge.item_b
        w = edge.weight
        if a == b or w == 0.0:
            continue
        nodes_set.add(a)
        nodes_set.add(b)
        if a not in wins:
            wins[a] = 0.0
            pair_totals[a] = {}
        if b not in wins:
            wins[b] = 0.0
            pair_totals[b] = {}

        if edge.outcome == "a_better":
            wins[a] += w
        elif edge.outcome == "b_better":
            wins[b] += w
        else:
            # both_great, both_dull, and tie are symmetric pairwise draws.
            half = 0.5 * w
            wins[a] += half
            wins[b] += half

        pair_totals[a][b] = pair_totals[a].get(b, 0.0) + w
        pair_totals[b][a] = pair_totals[b].get(a, 0.0) + w

    if not nodes_set:
        return {}

    nodes = sorted(nodes_set)
    # Index-based representation keeps updates deterministic and fast.
    idx = {name: i for i, name in enumerate(nodes)}
    n = len(nodes)
    w_vec = [wins[name] for name in nodes]
    adj: list[list[tuple[int, float]]] = [
        [(idx[other], pair_totals[name][other]) for other in sorted(pair_totals[name])]
        for name in nodes
    ]
    log_p = [0.0] * n
    p = [1.0] * n

    for _ in range(safe_max_iter):
        max_delta = 0.0
        next_log_p = [0.0] * n
        for i in range(n):
            p_i = p[i]
            denom = safe_prior / (p_i + 1.0)
            for j, n_ij in adj[i]:
                denom += n_ij / (p_i + p[j])
            target_p = (w_vec[i] + alpha) / denom
            target_log_p = math.log(max(target_p, 1e-18))
            updated_log_p = (1.0 - safe_damping) * log_p[i] + safe_damping * target_log_p
            if updated_log_p > BT_LOG_BOUND:
                updated_log_p = BT_LOG_BOUND
            elif updated_log_p < -BT_LOG_BOUND:
                updated_log_p = -BT_LOG_BOUND
            next_log_p[i] = updated_log_p
            diff = abs(updated_log_p - log_p[i])
            if diff > max_delta:
                max_delta = diff
        log_p = next_log_p
        p = [math.exp(val) for val in log_p]
        if max_delta < safe_tol:
            break

    return {nodes[i]: _clamp01(p[i] / (p[i] + 1.0)) for i in range(n)}


def aggregate_arena_duel_counts(
    edges: Sequence[ArenaDuelEdge],
    *,
    consensus_weight: float = 1.0,
    prior_strength: float = BT_PRIOR_STRENGTH,
) -> dict[str, ArenaDuelCounts]:
    """Fold pairwise :class:`ArenaDuelEdge` records into per-item counts + BT scores."""
    bt_scores = fit_bradley_terry_scores(edges, prior_strength=prior_strength)
    if not bt_scores:
        return {}

    acc: dict[str, dict[str, int]] = {
        key: {
            "wins": 0,
            "losses": 0,
            "ties": 0,
            "great_tags": 0,
            "dull_tags": 0,
        }
        for key in bt_scores
    }

    for edge in edges:
        if edge.item_a == edge.item_b or edge.weight == 0.0:
            continue
        a_bucket = acc[edge.item_a]
        b_bucket = acc[edge.item_b]
        if edge.outcome == "a_better":
            a_bucket["wins"] += 1
            b_bucket["losses"] += 1
        elif edge.outcome == "b_better":
            a_bucket["losses"] += 1
            b_bucket["wins"] += 1
        elif edge.outcome == "both_great":
            a_bucket["ties"] += 1
            b_bucket["ties"] += 1
            a_bucket["great_tags"] += 1
            b_bucket["great_tags"] += 1
        elif edge.outcome == "both_dull":
            a_bucket["ties"] += 1
            b_bucket["ties"] += 1
            a_bucket["dull_tags"] += 1
            b_bucket["dull_tags"] += 1
        else:
            a_bucket["ties"] += 1
            b_bucket["ties"] += 1

    return {
        key: ArenaDuelCounts(
            wins=bucket["wins"],
            losses=bucket["losses"],
            ties=bucket["ties"],
            great_tags=bucket["great_tags"],
            dull_tags=bucket["dull_tags"],
            consensus_weight=consensus_weight,
            bradley_terry_score=bt_scores[key],
        )
        for key, bucket in sorted(acc.items())
    }


# --- Profile output dataclass ---


@dataclass(frozen=True)
class BehavioralTasteProfile:
    """Calibrated, Empirical-Bayes-shrunk taste profile for a single item."""

    item_key: str
    source_kind: str
    taste_score: float
    confidence: float
    interest_score: float
    craft_score: float
    n_eff: float
    writer_prompt_flags: tuple[str, ...]
    card_rating_score: Optional[float] = None
    discover_score: Optional[float] = None
    arena_duel_score: Optional[float] = None
    card_n_eff: float = 0.0
    discover_n_eff: float = 0.0
    arena_n_eff: float = 0.0
    interest_n_eff: float = 0.0
    craft_n_eff: float = 0.0
    card_up_rate: float = NEUTRAL_SCORE
    card_not_interesting_share: float = 0.0
    card_unknown_subject_share: float = 0.0
    card_too_obvious_share: float = 0.0
    card_confusing_share: float = 0.0
    card_too_hard_share: float = 0.0
    discover_engage_rate: float = 0.0
    discover_dismiss_rate: float = 0.0
    arena_win_rate: float = NEUTRAL_SCORE
    arena_tag_score: float = NEUTRAL_SCORE

    def to_feature_dict(self) -> dict[str, float]:
        """Return strictly flat, finite numeric features for E1/E2 training tables.

        Contains zero strings, zero item keys, zero user identifiers, and zero PII.
        """
        raw: dict[str, float] = {
            "taste_score": self.taste_score,
            "confidence": self.confidence,
            "interest_score": self.interest_score,
            "craft_score": self.craft_score,
            "n_eff": self.n_eff,
            "log1p_n_eff": math.log1p(max(0.0, self.n_eff)),
            "card_rating_score": (
                self.card_rating_score
                if self.card_rating_score is not None
                else NEUTRAL_SCORE
            ),
            "discover_score": (
                self.discover_score
                if self.discover_score is not None
                else NEUTRAL_SCORE
            ),
            "arena_duel_score": (
                self.arena_duel_score
                if self.arena_duel_score is not None
                else NEUTRAL_SCORE
            ),
            "card_n_eff": self.card_n_eff,
            "discover_n_eff": self.discover_n_eff,
            "arena_n_eff": self.arena_n_eff,
            "interest_n_eff": self.interest_n_eff,
            "craft_n_eff": self.craft_n_eff,
            "has_card_signal": 1.0 if self.card_n_eff > 0.0 else 0.0,
            "has_discover_signal": 1.0 if self.discover_n_eff > 0.0 else 0.0,
            "has_arena_signal": 1.0 if self.arena_n_eff > 0.0 else 0.0,
            "card_up_rate": self.card_up_rate,
            "card_not_interesting_share": self.card_not_interesting_share,
            "card_unknown_subject_share": self.card_unknown_subject_share,
            "card_too_obvious_share": self.card_too_obvious_share,
            "card_confusing_share": self.card_confusing_share,
            "card_too_hard_share": self.card_too_hard_share,
            "discover_engage_rate": self.discover_engage_rate,
            "discover_dismiss_rate": self.discover_dismiss_rate,
            "arena_win_rate": self.arena_win_rate,
            "arena_tag_score": self.arena_tag_score,
            "flag_low_sample": 1.0 if "low_sample" in self.writer_prompt_flags else 0.0,
            "flag_high_resonance": (
                1.0 if "high_resonance" in self.writer_prompt_flags else 0.0
            ),
            "flag_avoid_boring": (
                1.0 if "avoid_boring" in self.writer_prompt_flags else 0.0
            ),
            "flag_clarify_wording": (
                1.0 if "clarify_wording" in self.writer_prompt_flags else 0.0
            ),
            "flag_drop_niche_subject": (
                1.0 if "drop_niche_subject" in self.writer_prompt_flags else 0.0
            ),
            "flag_avoid_obvious": (
                1.0 if "avoid_obvious" in self.writer_prompt_flags else 0.0
            ),
            "flag_recalibrate_difficulty": (
                1.0 if "recalibrate_difficulty" in self.writer_prompt_flags else 0.0
            ),
            "flag_check_stale_odds": (
                1.0 if "check_stale_odds" in self.writer_prompt_flags else 0.0
            ),
            "flag_avoid_forced_pairing": (
                1.0 if "avoid_forced_pairing" in self.writer_prompt_flags else 0.0
            ),
        }
        return {
            key: _finite_float(val, 0.0)
            for key, val in raw.items()
            if key not in _FORBIDDEN_OUTPUT_KEYS
        }

    def to_summary_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable, zero-PII summary dict for inspection/logging."""
        return {
            "item_key": self.item_key,
            "source_kind": self.source_kind,
            "taste_score": _finite_float(self.taste_score, NEUTRAL_SCORE),
            "confidence": _finite_float(self.confidence, 0.0),
            "interest_score": _finite_float(self.interest_score, NEUTRAL_SCORE),
            "craft_score": _finite_float(self.craft_score, NEUTRAL_SCORE),
            "n_eff": _finite_float(self.n_eff, 0.0),
            "writer_prompt_flags": list(self.writer_prompt_flags),
            "features": self.to_feature_dict(),
        }


# --- Per-stream signal extraction ---


def _card_stream_stats(
    counts: Optional[GameCardRatingCounts],
    prior_strength: float,
) -> dict[str, Any]:
    if counts is None:
        return {
            "pos": 0.0,
            "neg": 0.0,
            "n_eff": 0.0,
            "score": None,
            "interest_pos": 0.0,
            "interest_neg": 0.0,
            "craft_pos": 0.0,
            "craft_neg": 0.0,
            "up_rate": NEUTRAL_SCORE,
            "shares": {
                "not_interesting": 0.0,
                "unknown_subject": 0.0,
                "too_obvious": 0.0,
                "confusing": 0.0,
                "too_hard": 0.0,
            },
        }
    up = counts.up
    eff_down = counts.effective_down
    total = up + eff_down
    if total <= 0:
        return {
            "pos": 0.0,
            "neg": 0.0,
            "n_eff": 0.0,
            "score": None,
            "interest_pos": 0.0,
            "interest_neg": 0.0,
            "craft_pos": 0.0,
            "craft_neg": 0.0,
            "up_rate": NEUTRAL_SCORE,
            "shares": {
                "not_interesting": 0.0,
                "unknown_subject": 0.0,
                "too_obvious": 0.0,
                "confusing": 0.0,
                "too_hard": 0.0,
            },
        }

    unattr = counts.unattributed_down
    interest_neg = (
        INTEREST_DOWN_WEIGHTS["not_interesting"] * counts.not_interesting
        + INTEREST_DOWN_WEIGHTS["unknown_subject"] * counts.unknown_subject
        + INTEREST_DOWN_WEIGHTS["too_obvious"] * counts.too_obvious
        + UNATTRIBUTED_DOWN_SPLIT_WEIGHT * unattr
    )
    craft_neg = (
        CRAFT_DOWN_WEIGHTS["confusing"] * counts.confusing
        + CRAFT_DOWN_WEIGHTS["too_hard"] * counts.too_hard
        + UNATTRIBUTED_DOWN_SPLIT_WEIGHT * unattr
    )

    pos = float(up)
    neg = float(eff_down)
    n_eff = pos + neg
    denom_f = float(total)
    return {
        "pos": pos,
        "neg": neg,
        "n_eff": n_eff,
        "score": _beta_shrink(pos, neg, prior_strength),
        "interest_pos": pos,
        "interest_neg": interest_neg,
        "craft_pos": pos,
        "craft_neg": craft_neg,
        "up_rate": _clamp01(pos / denom_f),
        "shares": {
            "not_interesting": _clamp01(counts.not_interesting / denom_f),
            "unknown_subject": _clamp01(counts.unknown_subject / denom_f),
            "too_obvious": _clamp01(counts.too_obvious / denom_f),
            "confusing": _clamp01(counts.confusing / denom_f),
            "too_hard": _clamp01(counts.too_hard / denom_f),
        },
    }


def _discover_stream_stats(
    counts: Optional[DiscoverInteractionCounts],
    prior_strength: float,
) -> dict[str, Any]:
    if counts is None:
        return {
            "pos": 0.0,
            "neg": 0.0,
            "n_eff": 0.0,
            "score": None,
            "engage_rate": 0.0,
            "dismiss_rate": 0.0,
        }
    explicit_actions = (
        counts.likes + counts.pins + counts.dismisses + counts.detail_clicks
    )
    eff_impressions = max(counts.impressions, explicit_actions)
    if eff_impressions <= 0:
        return {
            "pos": 0.0,
            "neg": 0.0,
            "n_eff": 0.0,
            "score": None,
            "engage_rate": 0.0,
            "dismiss_rate": 0.0,
        }
    passive_skips = max(0, eff_impressions - explicit_actions)
    pos = (
        DISCOVER_LIKE_WEIGHT * counts.likes
        + DISCOVER_PIN_WEIGHT * counts.pins
        + DISCOVER_DETAIL_CLICK_WEIGHT * counts.detail_clicks
    )
    neg = (
        DISCOVER_DISMISS_WEIGHT * counts.dismisses
        + DISCOVER_PASSIVE_SKIP_WEIGHT * passive_skips
    )
    n_eff = pos + neg
    if n_eff <= 0.0:
        return {
            "pos": 0.0,
            "neg": 0.0,
            "n_eff": 0.0,
            "score": None,
            "engage_rate": 0.0,
            "dismiss_rate": 0.0,
        }
    imp_f = float(eff_impressions)
    engage_rate = _clamp01(
        (counts.likes + counts.pins + counts.detail_clicks) / imp_f
    )
    dismiss_rate = _clamp01(counts.dismisses / imp_f)
    return {
        "pos": pos,
        "neg": neg,
        "n_eff": n_eff,
        "score": _beta_shrink(pos, neg, prior_strength),
        "engage_rate": engage_rate,
        "dismiss_rate": dismiss_rate,
    }


def _arena_stream_stats(
    counts: Optional[ArenaDuelCounts],
    prior_strength: float,
) -> dict[str, Any]:
    if counts is None or counts.consensus_weight <= 0.0:
        return {
            "pos": 0.0,
            "neg": 0.0,
            "n_eff": 0.0,
            "score": None,
            "interest_pos": 0.0,
            "interest_neg": 0.0,
            "craft_pos": 0.0,
            "craft_neg": 0.0,
            "win_rate": NEUTRAL_SCORE,
            "tag_score": NEUTRAL_SCORE,
        }

    cw = counts.consensus_weight
    duel_total = counts.duel_total
    tag_total = counts.verdict_tag_total

    if duel_total > 0:
        if counts.bradley_terry_score is not None:
            duel_pos_raw = counts.bradley_terry_score * duel_total
            duel_neg_raw = (1.0 - counts.bradley_terry_score) * duel_total
            win_rate = counts.bradley_terry_score
        else:
            duel_pos_raw = counts.wins + 0.5 * counts.ties
            duel_neg_raw = counts.losses + 0.5 * counts.ties
            win_rate = _clamp01(duel_pos_raw / float(duel_total))
        duel_pos = duel_pos_raw * cw * ARENA_DUEL_STREAM_WEIGHT
        duel_neg = duel_neg_raw * cw * ARENA_DUEL_STREAM_WEIGHT
    else:
        duel_pos = 0.0
        duel_neg = 0.0
        win_rate = NEUTRAL_SCORE

    if tag_total > 0:
        tag_pos_raw = (
            ARENA_TAG_POS_WEIGHTS["great"] * counts.great_tags
            + ARENA_TAG_POS_WEIGHTS["keep"] * counts.keep_tags
            + ARENA_TAG_POS_WEIGHTS["dull"] * counts.dull_tags
            + ARENA_TAG_POS_WEIGHTS["drop"] * counts.drop_tags
        )
        tag_neg_raw = float(tag_total) - tag_pos_raw
        tag_score = _clamp01(tag_pos_raw / float(tag_total))
        tag_pos = tag_pos_raw * cw * ARENA_TAG_STREAM_WEIGHT
        tag_neg = tag_neg_raw * cw * ARENA_TAG_STREAM_WEIGHT
    else:
        tag_pos = 0.0
        tag_neg = 0.0
        tag_score = NEUTRAL_SCORE

    # Micro-tags separate interest vs craft defects cleanly.
    interest_issue_neg = (
        counts.too_niche_tags * 0.90 + counts.too_obvious_tags * 0.85
    ) * cw
    craft_issue_neg = (
        counts.confusing_wording_tags * 1.0
        + counts.stale_odds_tags * 0.95
        + counts.forced_pairing_tags * 0.85
    ) * cw

    pos = duel_pos + tag_pos
    neg = duel_neg + tag_neg
    n_eff = pos + neg + interest_issue_neg + craft_issue_neg
    if n_eff <= 0.0:
        return {
            "pos": 0.0,
            "neg": 0.0,
            "n_eff": 0.0,
            "score": None,
            "interest_pos": 0.0,
            "interest_neg": 0.0,
            "craft_pos": 0.0,
            "craft_neg": 0.0,
            "win_rate": NEUTRAL_SCORE,
            "tag_score": NEUTRAL_SCORE,
        }

    # Interest gets duel preference + verdict tags + interest micro-tags.
    interest_pos = duel_pos + tag_pos
    interest_neg = duel_neg + tag_neg + interest_issue_neg
    # Craft gets positive verdict tags + craft micro-tags (and never dullness alone).
    craft_pos = tag_pos
    craft_neg = craft_issue_neg

    return {
        "pos": pos,
        "neg": neg,
        "n_eff": pos + neg,
        "score": _beta_shrink(pos, neg, prior_strength),
        "interest_pos": interest_pos,
        "interest_neg": interest_neg,
        "craft_pos": craft_pos,
        "craft_neg": craft_neg,
        "win_rate": win_rate,
        "tag_score": tag_score,
    }


def _derive_writer_prompt_flags(
    *,
    n_eff: float,
    taste_score: float,
    interest_score: float,
    card_ratings: Optional[GameCardRatingCounts],
    discover: Optional[DiscoverInteractionCounts],
    arena: Optional[ArenaDuelCounts],
    discover_dismiss_rate: float,
) -> tuple[str, ...]:
    flags: list[str] = []

    if n_eff < LOW_SAMPLE_N_EFF:
        flags.append("low_sample")
    elif (
        n_eff >= HIGH_RESONANCE_MIN_N_EFF
        and taste_score >= HIGH_RESONANCE_TASTE_THRESHOLD
        and interest_score >= HIGH_RESONANCE_INTEREST_THRESHOLD
    ):
        flags.append("high_resonance")

    card_total = (card_ratings.up + card_ratings.effective_down) if card_ratings else 0
    arena_active = arena is not None and arena.consensus_weight > 0.0
    arena_tag_total = arena.verdict_tag_total if arena_active else 0
    arena_duel_total = arena.duel_total if arena_active else 0
    arena_denom = max(arena_tag_total, arena_duel_total)

    not_interesting = card_ratings.not_interesting if card_ratings else 0
    unknown_subject = card_ratings.unknown_subject if card_ratings else 0
    too_obvious = card_ratings.too_obvious if card_ratings else 0
    confusing = card_ratings.confusing if card_ratings else 0
    too_hard = card_ratings.too_hard if card_ratings else 0

    arena_dull_drop = (arena.dull_tags + arena.drop_tags) if arena_active else 0
    arena_confusing = arena.confusing_wording_tags if arena_active else 0
    arena_too_niche = arena.too_niche_tags if arena_active else 0
    arena_too_obvious = arena.too_obvious_tags if arena_active else 0
    arena_forced = arena.forced_pairing_tags if arena_active else 0
    arena_stale = arena.stale_odds_tags if arena_active else 0

    # 1. Boring / low-interest subject signal.
    boring_card = (
        card_total > 0
        and not_interesting >= FLAG_MIN_REASON_COUNT
        and (not_interesting / card_total) >= FLAG_MIN_REASON_SHARE
    )
    boring_arena = (
        arena_tag_total > 0
        and arena_dull_drop >= FLAG_MIN_ARENA_DULL_DROP_COUNT
        and (arena_dull_drop / arena_tag_total) >= FLAG_MIN_ARENA_DULL_DROP_SHARE
    )
    boring_discover = (
        discover is not None
        and discover.dismisses >= FLAG_MIN_DISCOVER_DISMISS_COUNT
        and discover_dismiss_rate >= FLAG_MIN_DISCOVER_DISMISS_RATE
    )
    if boring_card or boring_arena or boring_discover:
        flags.append("avoid_boring")

    # 2. Niche / unknown subject signal.
    niche_count = unknown_subject + arena_too_niche
    niche_denom = (card_total if unknown_subject else 0) + (
        arena_denom if arena_too_niche else 0
    )
    if (
        niche_denom > 0
        and niche_count >= FLAG_MIN_REASON_COUNT
        and (niche_count / niche_denom) >= FLAG_MIN_REASON_SHARE
    ):
        flags.append("drop_niche_subject")

    # 3. Too obvious signal.
    obvious_count = too_obvious + arena_too_obvious
    obvious_denom = (card_total if too_obvious else 0) + (
        arena_denom if arena_too_obvious else 0
    )
    if (
        obvious_denom > 0
        and obvious_count >= FLAG_MIN_REASON_COUNT
        and (obvious_count / obvious_denom) >= FLAG_MIN_REASON_SHARE
    ):
        flags.append("avoid_obvious")

    # 4. Confusing wording signal (craft issue, separate from boring).
    confusing_count = confusing + arena_confusing
    confusing_denom = (card_total if confusing else 0) + (
        arena_denom if arena_confusing else 0
    )
    if (
        confusing_denom > 0
        and confusing_count >= FLAG_MIN_REASON_COUNT
        and (confusing_count / confusing_denom) >= FLAG_MIN_REASON_SHARE
    ):
        flags.append("clarify_wording")

    # 5. Difficulty calibration signal.
    if (
        card_total > 0
        and too_hard >= FLAG_MIN_REASON_COUNT
        and (too_hard / card_total) >= FLAG_MIN_REASON_SHARE
    ):
        flags.append("recalibrate_difficulty")

    # 6. Arena-specific craft tags.
    if (
        arena_denom > 0
        and arena_stale >= FLAG_MIN_REASON_COUNT
        and (arena_stale / arena_denom) >= FLAG_MIN_REASON_SHARE
    ):
        flags.append("check_stale_odds")

    if (
        arena_denom > 0
        and arena_forced >= FLAG_MIN_REASON_COUNT
        and (arena_forced / arena_denom) >= FLAG_MIN_REASON_SHARE
    ):
        flags.append("avoid_forced_pairing")

    return tuple(flags)


# --- Public API ---


def build_behavioral_taste_profile(
    item_key: str,
    source_kind: str = "mixed",
    *,
    card_ratings: Optional[GameCardRatingCounts] = None,
    discover: Optional[DiscoverInteractionCounts] = None,
    arena: Optional[ArenaDuelCounts] = None,
    prior_strength: float = TASTE_PRIOR_STRENGTH,
) -> BehavioralTasteProfile:
    """Aggregate game ratings, Discover interactions, and Arena duels into one profile."""
    clean_key = str(item_key or "").strip()
    clean_kind = str(source_kind or "mixed").strip() or "mixed"
    safe_prior = max(1e-6, _finite_float(prior_strength, TASTE_PRIOR_STRENGTH))

    card_stats = _card_stream_stats(card_ratings, safe_prior)
    disc_stats = _discover_stream_stats(discover, safe_prior)
    arena_stats = _arena_stream_stats(arena, safe_prior)

    # Single pooled Empirical-Bayes update avoids double-shrinking across streams.
    total_pos = (
        CARD_STREAM_WEIGHT * card_stats["pos"]
        + DISCOVER_STREAM_WEIGHT * disc_stats["pos"]
        + ARENA_STREAM_WEIGHT * arena_stats["pos"]
    )
    total_neg = (
        CARD_STREAM_WEIGHT * card_stats["neg"]
        + DISCOVER_STREAM_WEIGHT * disc_stats["neg"]
        + ARENA_STREAM_WEIGHT * arena_stats["neg"]
    )
    n_eff = total_pos + total_neg

    interest_pos = (
        CARD_STREAM_WEIGHT * card_stats["interest_pos"]
        + DISCOVER_STREAM_WEIGHT * disc_stats["pos"]
        + ARENA_STREAM_WEIGHT * arena_stats["interest_pos"]
    )
    interest_neg = (
        CARD_STREAM_WEIGHT * card_stats["interest_neg"]
        + DISCOVER_STREAM_WEIGHT * disc_stats["neg"]
        + ARENA_STREAM_WEIGHT * arena_stats["interest_neg"]
    )
    interest_n_eff = interest_pos + interest_neg

    craft_pos = (
        CARD_STREAM_WEIGHT * card_stats["craft_pos"]
        + ARENA_STREAM_WEIGHT * arena_stats["craft_pos"]
    )
    craft_neg = (
        CARD_STREAM_WEIGHT * card_stats["craft_neg"]
        + ARENA_STREAM_WEIGHT * arena_stats["craft_neg"]
    )
    craft_n_eff = craft_pos + craft_neg

    taste_score = (
        _beta_shrink(total_pos, total_neg, safe_prior) if n_eff > 0.0 else NEUTRAL_SCORE
    )
    interest_score = (
        _beta_shrink(interest_pos, interest_neg, safe_prior)
        if interest_n_eff > 0.0
        else NEUTRAL_SCORE
    )
    craft_score = (
        _beta_shrink(craft_pos, craft_neg, safe_prior)
        if craft_n_eff > 0.0
        else NEUTRAL_SCORE
    )
    confidence = _confidence_from_n_eff(n_eff)

    flags = _derive_writer_prompt_flags(
        n_eff=n_eff,
        taste_score=taste_score,
        interest_score=interest_score,
        card_ratings=card_ratings,
        discover=discover,
        arena=arena,
        discover_dismiss_rate=disc_stats["dismiss_rate"],
    )

    shares = card_stats["shares"]
    return BehavioralTasteProfile(
        item_key=clean_key,
        source_kind=clean_kind,
        taste_score=taste_score,
        confidence=confidence,
        interest_score=interest_score,
        craft_score=craft_score,
        n_eff=n_eff,
        writer_prompt_flags=flags,
        card_rating_score=card_stats["score"],
        discover_score=disc_stats["score"],
        arena_duel_score=arena_stats["score"],
        card_n_eff=card_stats["n_eff"],
        discover_n_eff=disc_stats["n_eff"],
        arena_n_eff=arena_stats["n_eff"],
        interest_n_eff=interest_n_eff,
        craft_n_eff=craft_n_eff,
        card_up_rate=card_stats["up_rate"],
        card_not_interesting_share=shares["not_interesting"],
        card_unknown_subject_share=shares["unknown_subject"],
        card_too_obvious_share=shares["too_obvious"],
        card_confusing_share=shares["confusing"],
        card_too_hard_share=shares["too_hard"],
        discover_engage_rate=disc_stats["engage_rate"],
        discover_dismiss_rate=disc_stats["dismiss_rate"],
        arena_win_rate=arena_stats["win_rate"],
        arena_tag_score=arena_stats["tag_score"],
    )


def rank_taste_adjustment(
    profile: BehavioralTasteProfile,
    max_delta: float = DEFAULT_MAX_RANK_DELTA,
) -> float:
    """Return a strictly bounded, confidence-weighted signed ranking delta.

    Result lies in ``[-max_delta, +max_delta]``:
    - ``0.0`` when ``confidence == 0.0`` or ``taste_score == 0.5``.
    - Callers needing a multiplicative boost can apply ``1.0 + delta``.
    """
    if isinstance(max_delta, bool):
        raise ValueError("max_delta must be a finite non-negative float")
    safe_max = float(max_delta)
    if not math.isfinite(safe_max) or safe_max < 0.0:
        raise ValueError(
            f"max_delta must be finite and non-negative, got {max_delta!r}"
        )
    if safe_max == 0.0:
        return 0.0
    conf = _clamp01(profile.confidence)
    centered = 2.0 * _clamp01(profile.taste_score) - 1.0
    delta = safe_max * conf * centered
    if delta > safe_max:
        return safe_max
    if delta < -safe_max:
        return -safe_max
    return delta

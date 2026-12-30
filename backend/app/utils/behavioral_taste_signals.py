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
_THRESHOLD_EPS = 1e-12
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
        "evidence_id",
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
    """Aggregate crowd interaction counts for a Discover market or story.

    Overlap contract: ``likes`` and ``dismisses`` are treated as mutually
    exclusive per impression, whereas ``pins`` and ``detail_clicks`` may occur
    on the same impression as a like or dismiss. Consequently the minimum
    number of unique impressions implied by the counts is
    ``max(likes + dismisses, pins, detail_clicks)``, never the raw sum of all
    four action counters.
    """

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
    """Aggregate Taste Arena pairwise duel counts and verdict tags.

    Count fields accept non-negative finite floats (while remaining fully
    compatible with integer inputs) so weighted pairwise observations such as
    ``100`` edges of weight ``0.01`` preserve exact effective mass (``1.0``).
    """

    wins: float = 0.0
    losses: float = 0.0
    ties: float = 0.0
    great_tags: float = 0.0
    keep_tags: float = 0.0
    dull_tags: float = 0.0
    drop_tags: float = 0.0
    consensus_weight: float = 1.0
    confusing_wording_tags: float = 0.0
    too_niche_tags: float = 0.0
    too_obvious_tags: float = 0.0
    forced_pairing_tags: float = 0.0
    stale_odds_tags: float = 0.0
    bradley_terry_score: Optional[float] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "wins", _non_neg_float(self.wins))
        object.__setattr__(self, "losses", _non_neg_float(self.losses))
        object.__setattr__(self, "ties", _non_neg_float(self.ties))
        object.__setattr__(self, "great_tags", _non_neg_float(self.great_tags))
        object.__setattr__(self, "keep_tags", _non_neg_float(self.keep_tags))
        object.__setattr__(self, "dull_tags", _non_neg_float(self.dull_tags))
        object.__setattr__(self, "drop_tags", _non_neg_float(self.drop_tags))
        object.__setattr__(
            self,
            "consensus_weight",
            _non_neg_float(self.consensus_weight, max_value=MAX_CONSENSUS_WEIGHT),
        )
        object.__setattr__(
            self,
            "confusing_wording_tags",
            _non_neg_float(self.confusing_wording_tags),
        )
        object.__setattr__(self, "too_niche_tags", _non_neg_float(self.too_niche_tags))
        object.__setattr__(
            self, "too_obvious_tags", _non_neg_float(self.too_obvious_tags)
        )
        object.__setattr__(
            self, "forced_pairing_tags", _non_neg_float(self.forced_pairing_tags)
        )
        object.__setattr__(self, "stale_odds_tags", _non_neg_float(self.stale_odds_tags))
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
            wins=row.get("wins", 0.0),
            losses=row.get("losses", 0.0),
            ties=row.get("ties", 0.0),
            great_tags=row.get("great_tags", 0.0),
            keep_tags=row.get("keep_tags", 0.0),
            dull_tags=row.get("dull_tags", 0.0),
            drop_tags=row.get("drop_tags", 0.0),
            consensus_weight=row.get("consensus_weight", 1.0),
            confusing_wording_tags=row.get("confusing_wording_tags", 0.0),
            too_niche_tags=row.get("too_niche_tags", 0.0),
            too_obvious_tags=row.get("too_obvious_tags", 0.0),
            forced_pairing_tags=row.get("forced_pairing_tags", 0.0),
            stale_odds_tags=row.get("stale_odds_tags", 0.0),
            bradley_terry_score=row.get("bradley_terry_score"),
        )

    @property
    def duel_total(self) -> float:
        return self.wins + self.losses + self.ties

    @property
    def verdict_tag_total(self) -> float:
        return self.great_tags + self.keep_tags + self.dull_tags + self.drop_tags


@dataclass(frozen=True)
class ArenaDuelEdge:
    """One anonymized pairwise duel observation between two item keys.

    When ``evidence_id`` is provided, repeated observations sharing the same
    ``evidence_id`` are deduplicated (first-seen wins) before fitting
    Bradley-Terry scores or aggregating counts. ``evidence_id`` is never
    emitted on :class:`BehavioralTasteProfile` or exported feature dicts.
    """

    item_a: str
    item_b: str
    outcome: str
    weight: float = 1.0
    evidence_id: Optional[str] = None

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
        ev_id: Optional[str] = None
        if self.evidence_id is not None:
            cleaned = str(self.evidence_id).strip()
            ev_id = cleaned if cleaned else None
        object.__setattr__(self, "item_a", item_a)
        object.__setattr__(self, "item_b", item_b)
        object.__setattr__(self, "outcome", outcome)
        object.__setattr__(self, "weight", w)
        object.__setattr__(self, "evidence_id", ev_id)


def _dedupe_duel_edges(edges: Sequence[ArenaDuelEdge]) -> list[ArenaDuelEdge]:
    """Deduplicate edges sharing a non-empty ``evidence_id`` (first-seen wins)."""
    seen: set[str] = set()
    out: list[ArenaDuelEdge] = []
    for edge in edges:
        if edge.evidence_id is not None:
            if edge.evidence_id in seen:
                continue
            seen.add(edge.evidence_id)
        out.append(edge)
    return out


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
    deduped_edges = _dedupe_duel_edges(edges)
    safe_prior = max(1e-6, _finite_float(prior_strength, BT_PRIOR_STRENGTH))
    alpha = 0.5 * safe_prior
    safe_damping = min(1.0, max(0.05, _finite_float(damping, BT_DAMPING)))
    safe_max_iter = max(1, int(max_iter))
    safe_tol = max(1e-12, _finite_float(tol, BT_TOL))

    nodes_set: set[str] = set()
    win_terms: dict[str, list[float]] = {}
    pair_terms: dict[str, dict[str, list[float]]] = {}

    for edge in deduped_edges:
        a = edge.item_a
        b = edge.item_b
        w = edge.weight
        if a == b or w == 0.0:
            continue
        nodes_set.add(a)
        nodes_set.add(b)
        if a not in win_terms:
            win_terms[a] = []
            pair_terms[a] = {}
        if b not in win_terms:
            win_terms[b] = []
            pair_terms[b] = {}

        if edge.outcome == "a_better":
            win_terms[a].append(w)
        elif edge.outcome == "b_better":
            win_terms[b].append(w)
        else:
            # both_great, both_dull, and tie are symmetric pairwise draws.
            half = 0.5 * w
            win_terms[a].append(half)
            win_terms[b].append(half)

        pair_terms[a].setdefault(b, []).append(w)
        pair_terms[b].setdefault(a, []).append(w)

    if not nodes_set:
        return {}

    nodes = sorted(nodes_set)
    # Index-based representation + math.fsum keeps updates strictly order-invariant.
    idx = {name: i for i, name in enumerate(nodes)}
    n = len(nodes)
    w_vec = [math.fsum(win_terms[name]) for name in nodes]
    adj: list[list[tuple[int, float]]] = [
        [
            (idx[other], math.fsum(pair_terms[name][other]))
            for other in sorted(pair_terms[name])
        ]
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
    """Fold pairwise :class:`ArenaDuelEdge` records into weighted counts + BT scores.

    Accumulates ``edge.weight`` into ``wins``, ``losses``, ``ties``, and verdict
    tags so that ``1`` win of weight ``1.0`` and ``100`` wins of weight ``0.01``
    yield identical effective mass, Bradley-Terry scores, confidence, and rank
    adjustments. Edges sharing a non-empty ``evidence_id`` are deduplicated
    (first-seen wins) prior to fitting and counting.
    """
    deduped_edges = _dedupe_duel_edges(edges)
    bt_scores = fit_bradley_terry_scores(deduped_edges, prior_strength=prior_strength)
    if not bt_scores:
        return {}

    acc: dict[str, dict[str, list[float]]] = {
        key: {
            "wins": [],
            "losses": [],
            "ties": [],
            "great_tags": [],
            "dull_tags": [],
        }
        for key in bt_scores
    }

    for edge in deduped_edges:
        if edge.item_a == edge.item_b or edge.weight == 0.0:
            continue
        w = edge.weight
        a_bucket = acc[edge.item_a]
        b_bucket = acc[edge.item_b]
        if edge.outcome == "a_better":
            a_bucket["wins"].append(w)
            b_bucket["losses"].append(w)
        elif edge.outcome == "b_better":
            a_bucket["losses"].append(w)
            b_bucket["wins"].append(w)
        elif edge.outcome == "both_great":
            a_bucket["ties"].append(w)
            b_bucket["ties"].append(w)
            a_bucket["great_tags"].append(w)
            b_bucket["great_tags"].append(w)
        elif edge.outcome == "both_dull":
            a_bucket["ties"].append(w)
            b_bucket["ties"].append(w)
            a_bucket["dull_tags"].append(w)
            b_bucket["dull_tags"].append(w)
        else:
            a_bucket["ties"].append(w)
            b_bucket["ties"].append(w)

    return {
        key: ArenaDuelCounts(
            wins=math.fsum(bucket["wins"]),
            losses=math.fsum(bucket["losses"]),
            ties=math.fsum(bucket["ties"]),
            great_tags=math.fsum(bucket["great_tags"]),
            dull_tags=math.fsum(bucket["dull_tags"]),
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
    # likes and dismisses are mutually exclusive per impression, while pins and
    # detail_clicks can overlap with likes/dismisses on the same impression.
    min_unique_impressions = max(
        counts.likes + counts.dismisses,
        counts.pins,
        counts.detail_clicks,
    )
    eff_impressions = max(counts.impressions, min_unique_impressions)
    if eff_impressions <= 0:
        return {
            "pos": 0.0,
            "neg": 0.0,
            "n_eff": 0.0,
            "score": None,
            "engage_rate": 0.0,
            "dismiss_rate": 0.0,
        }
    passive_skips = max(0, eff_impressions - min_unique_impressions)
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

    duel_mean: Optional[float] = None
    if duel_total > 0.0:
        if counts.bradley_terry_score is not None:
            duel_mean = counts.bradley_terry_score
            win_rate = counts.bradley_terry_score
        else:
            duel_mean = _clamp01((counts.wins + 0.5 * counts.ties) / duel_total)
            win_rate = duel_mean
    else:
        win_rate = NEUTRAL_SCORE

    tag_mean: Optional[float] = None
    if tag_total > 0.0:
        tag_pos_raw = (
            ARENA_TAG_POS_WEIGHTS["great"] * counts.great_tags
            + ARENA_TAG_POS_WEIGHTS["keep"] * counts.keep_tags
            + ARENA_TAG_POS_WEIGHTS["dull"] * counts.dull_tags
            + ARENA_TAG_POS_WEIGHTS["drop"] * counts.drop_tags
        )
        tag_mean = _clamp01(tag_pos_raw / tag_total)
        tag_score = tag_mean
    else:
        tag_score = NEUTRAL_SCORE

    # Single-count effective mass: a draw tagged both_great/both_dull appears in
    # both duel_total and tag_total, so effective mass is max(duel, tag) rather
    # than their sum, and scores are blended by stream weight.
    arena_mass = max(duel_total, tag_total) * cw
    if duel_mean is not None and tag_mean is not None:
        blend_denom = ARENA_DUEL_STREAM_WEIGHT + ARENA_TAG_STREAM_WEIGHT
        blended_mean = _clamp01(
            (
                ARENA_DUEL_STREAM_WEIGHT * duel_mean
                + ARENA_TAG_STREAM_WEIGHT * tag_mean
            )
            / blend_denom
        )
        pos = blended_mean * arena_mass
        neg = (1.0 - blended_mean) * arena_mass
    elif duel_mean is not None:
        pos = duel_mean * arena_mass
        neg = (1.0 - duel_mean) * arena_mass
    elif tag_mean is not None:
        pos = tag_mean * arena_mass
        neg = (1.0 - tag_mean) * arena_mass
    else:
        pos = 0.0
        neg = 0.0

    # Micro-tags separate interest vs craft defects cleanly.
    interest_issue_neg = (
        counts.too_niche_tags * 0.90 + counts.too_obvious_tags * 0.85
    ) * cw
    craft_issue_neg = (
        counts.confusing_wording_tags * 1.0
        + counts.stale_odds_tags * 0.95
        + counts.forced_pairing_tags * 0.85
    ) * cw

    has_signal = (pos + neg + interest_issue_neg + craft_issue_neg) > 0.0
    if not has_signal:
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

    # Interest gets blended duel/verdict preference plus interest micro-tags.
    interest_pos = pos
    interest_neg = neg + interest_issue_neg
    # Craft positive credit comes ONLY from genuinely positive verdict tags
    # (great/keep) — never dull or drop — so both_dull stays neutral (0.5).
    craft_pos = (
        ARENA_TAG_POS_WEIGHTS["great"] * counts.great_tags
        + ARENA_TAG_POS_WEIGHTS["keep"] * counts.keep_tags
    ) * cw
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


def _reason_flag_fires(
    card_count: float,
    card_total: float,
    arena_count: float,
    arena_denom: float,
) -> bool:
    """Monotone cross-stream warning check.

    Fires when the card stream alone, the Arena stream alone, or the pooled
    count over fixed active exposure ``(card_total + arena_denom)`` meets the
    minimum count and share thresholds. Adding a complaint can never switch the
    denominator from one stream to both and suppress an active warning.
    """
    card_hits = (
        card_total > 0.0
        and (card_count + _THRESHOLD_EPS) >= FLAG_MIN_REASON_COUNT
        and (card_count / card_total) + _THRESHOLD_EPS >= FLAG_MIN_REASON_SHARE
    )
    arena_hits = (
        arena_denom > 0.0
        and (arena_count + _THRESHOLD_EPS) >= FLAG_MIN_REASON_COUNT
        and (arena_count / arena_denom) + _THRESHOLD_EPS >= FLAG_MIN_REASON_SHARE
    )
    pooled_denom = card_total + arena_denom
    pooled_count = card_count + arena_count
    pooled_hits = (
        pooled_denom > 0.0
        and (pooled_count + _THRESHOLD_EPS) >= FLAG_MIN_REASON_COUNT
        and (pooled_count / pooled_denom) + _THRESHOLD_EPS >= FLAG_MIN_REASON_SHARE
    )
    return card_hits or arena_hits or pooled_hits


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

    if n_eff < LOW_SAMPLE_N_EFF - _THRESHOLD_EPS:
        flags.append("low_sample")
    elif (
        (n_eff + _THRESHOLD_EPS) >= HIGH_RESONANCE_MIN_N_EFF
        and (taste_score + _THRESHOLD_EPS) >= HIGH_RESONANCE_TASTE_THRESHOLD
        and (interest_score + _THRESHOLD_EPS) >= HIGH_RESONANCE_INTEREST_THRESHOLD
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
        and (not_interesting + _THRESHOLD_EPS) >= FLAG_MIN_REASON_COUNT
        and (not_interesting / card_total) + _THRESHOLD_EPS >= FLAG_MIN_REASON_SHARE
    )
    boring_arena = (
        arena_tag_total > 0
        and (arena_dull_drop + _THRESHOLD_EPS) >= FLAG_MIN_ARENA_DULL_DROP_COUNT
        and (arena_dull_drop / arena_tag_total) + _THRESHOLD_EPS
        >= FLAG_MIN_ARENA_DULL_DROP_SHARE
    )
    boring_discover = (
        discover is not None
        and (discover.dismisses + _THRESHOLD_EPS) >= FLAG_MIN_DISCOVER_DISMISS_COUNT
        and (discover_dismiss_rate + _THRESHOLD_EPS) >= FLAG_MIN_DISCOVER_DISMISS_RATE
    )
    if boring_card or boring_arena or boring_discover:
        flags.append("avoid_boring")

    # 2. Niche / unknown subject signal (monotone across card + Arena streams).
    if _reason_flag_fires(unknown_subject, card_total, arena_too_niche, arena_denom):
        flags.append("drop_niche_subject")

    # 3. Too obvious signal (monotone across card + Arena streams).
    if _reason_flag_fires(too_obvious, card_total, arena_too_obvious, arena_denom):
        flags.append("avoid_obvious")

    # 4. Confusing wording signal (craft issue, separate from boring; monotone).
    if _reason_flag_fires(confusing, card_total, arena_confusing, arena_denom):
        flags.append("clarify_wording")

    # 5. Difficulty calibration signal.
    if (
        card_total > 0
        and (too_hard + _THRESHOLD_EPS) >= FLAG_MIN_REASON_COUNT
        and (too_hard / card_total) + _THRESHOLD_EPS >= FLAG_MIN_REASON_SHARE
    ):
        flags.append("recalibrate_difficulty")

    # 6. Arena-specific craft tags.
    if (
        arena_denom > 0
        and (arena_stale + _THRESHOLD_EPS) >= FLAG_MIN_REASON_COUNT
        and (arena_stale / arena_denom) + _THRESHOLD_EPS >= FLAG_MIN_REASON_SHARE
    ):
        flags.append("check_stale_odds")

    if (
        arena_denom > 0
        and (arena_forced + _THRESHOLD_EPS) >= FLAG_MIN_REASON_COUNT
        and (arena_forced / arena_denom) + _THRESHOLD_EPS >= FLAG_MIN_REASON_SHARE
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

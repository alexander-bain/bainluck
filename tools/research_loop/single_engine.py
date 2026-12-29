"""Single-market ranking engine, baselines, diversity selector, and data loader.

Implements four comparable standalone ranking models sharing one interface:
  - ``B0_Random``: deterministic SHA-256 seeded uniform baseline.
  - ``B1_Discover_Incumbent``: live Discover incumbent score baseline.
  - ``B2_FunRank_Hashed``: faithful wrapper/mirror of ``backend/app/utils/fun_rank.py``
    signed hashing (8192 buckets, word + bigram + char 4-gram, L2-reg logistic
    plus pairwise preference pairs) without ``practice(key)`` hash-split rejections.
  - ``E1_SingleStack``: out-of-fold dense/TF-IDF-SVD semantic probes + rich
    geometry/intuition/psychometric/structure/low-prior features + coupled
    Two-Head logistic regression (Head 1A ``P_playable``, Head 1B
    ``P_great_given_playable`` trained jointly with Bradley-Terry pairwise loss)
    + out-of-fold Platt calibration.

Also exposes ``E1_SingleStack(mode="single_binary")`` for the ablation proving
the Two-Head + BT formulation against collapsing ``keep`` and ``dull`` into 0.

Uses ``numpy`` / ``scipy`` when available with clean pure-Python stdlib fallbacks.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import struct
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .split_guard import primary_subjects, story_components, subject_components, subject_keys

try:
    import numpy as np  # type: ignore

    _HAS_NUMPY = True
except Exception:  # pragma: no cover
    np = None  # type: ignore
    _HAS_NUMPY = False

try:
    from scipy import sparse  # type: ignore
    from scipy.optimize import minimize  # type: ignore
    from scipy.sparse.linalg import svds  # type: ignore

    _HAS_SCIPY = True
except Exception:  # pragma: no cover
    sparse = None  # type: ignore
    minimize = None  # type: ignore
    svds = None  # type: ignore
    _HAS_SCIPY = False


def _try_import_fun_rank() -> Any | None:
    """Import ``backend.app.utils.fun_rank`` if reachable from repo root."""
    try:
        from backend.app.utils import fun_rank as fr  # type: ignore

        return fr
    except Exception:
        pass
    try:
        repo_root = Path(__file__).resolve().parents[2]
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        from backend.app.utils import fun_rank as fr  # type: ignore

        return fr
    except Exception:
        return None


_FUN_RANK_MOD = _try_import_fun_rank()

# ---------------------------------------------------------------------------
# Constants & helpers
# ---------------------------------------------------------------------------

FUN_RANK_FIELDS: tuple[str, ...] = (
    "familiarity",
    "surprise",
    "conversation",
    "intuition",
    "stakes",
    "novelty",
    "curiosity",
    "specificity",
)

UNIFORM_PSYCH_FIELDS: tuple[str, ...] = (
    "familiarity_score",
    "stakes_score",
    "is_arbitrary_line",
)

PARTIAL_CACHED_TRAIT_FIELDS: tuple[str, ...] = (
    "vivid_scene_score",
    "turning_point_score",
    "opposing_reasons_score",
    "rooting_interest_score",
    "novelty_score",
    "curiosity_score",
    "conversation_score",
    "intuition_score",
    "specificity_score",
    "surprise_score",
)

_MACRO_DOMAINS: tuple[str, ...] = (
    "sports",
    "entertainment_celebrity",
    "politics_law",
    "economy_weather",
    "tech_ai",
    "science_weird_religion",
)

_FOUNDER_12_PREDICATES = frozenset({
    "company_bankruptcy_distress",
    "super_bowl_halftime_performer",
    "time_person_of_year",
    "math_conjecture_solved",
    "artist_auction_record",
    "celebrity_engagement",
    "celebrity_pregnancy",
    "album_release",
    "movie_or_game_delay",
    "presidential_campaign_launch",
    "company_acquisition",
    "athlete_retirement",
    "award_win",
})

LOW_PRIOR_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "fantasy_football",
        re.compile(r"\b(fantasy\s+football|fantasy\s+points|ppr|half[- ]ppr|adp)\b", re.I),
    ),
    (
        "revenue",
        re.compile(r"\b(revenue|sales\s+exceed|arr\b|mrr\b|quarterly\s+sales)\b", re.I),
    ),
    (
        "stock_price",
        re.compile(
            r"\b(stock\s+price|share\s+price|close\s+above\s+\$|close\s+below\s+\$|"
            r"nasdaq|s&p\s*500|spy\b|qqq\b|nvda|aapl|tsla|msft|amzn|meta\s+stock)\b",
            re.I,
        ),
    ),
    (
        "valuation",
        re.compile(
            r"\b(market\s+cap|valuation|worth\s+\$\d+|unicorn|ipo\s+valuation|trillion\s+market)\b",
            re.I,
        ),
    ),
    (
        "rotten_tomatoes",
        re.compile(r"\b(rotten\s+tomatoes|tomatometer|rt\s+score|metacritic)\b", re.I),
    ),
    (
        "second_round_playoff",
        re.compile(
            r"\b(second\s+round|2nd\s+round|divisional\s+round|conference\s+semifinals?|"
            r"round\s+of\s+16|sweet\s+16|elite\s+8)\b",
            re.I,
        ),
    ),
    (
        "ai_benchmark",
        re.compile(
            r"\b(lmsys|lmarena|chatbot\s+arena|mmlu|humaneval|swe[- ]bench|arc[- ]agi|"
            r"gpqa|benchmark\s+score|elo\s+rating\s+.*(llm|model|gpt|claude|gemini))\b",
            re.I,
        ),
    ),
    (
        "soccer",
        re.compile(
            r"\b(soccer|premier\s+league|epl\b|la\s+liga|serie\s+a|bundesliga|"
            r"ligue\s+1|champions\s+league|mls\b|fifa|world\s+cup\s+qualifier|europa\s+league)\b",
            re.I,
        ),
    ),
    (
        "video_games",
        re.compile(
            r"\b(video\s+game|steam\s+concurrent|esports|league\s+of\s+legends|"
            r"counter[- ]strike|cs2\b|valorant|dota|gta\s*6|gta\s*vi|nintendo|playstation|xbox)\b",
            re.I,
        ),
    ),
    (
        "gpu_rental",
        re.compile(r"\b(gpu\s+rental|h100\s+price|h200\s+price|b200\s+price|gpu\s+hour)\b", re.I),
    ),
    (
        "second_or_third_place",
        re.compile(
            r"\b(2nd\s+place|second\s+place|3rd\s+place|third\s+place|runner[- ]up|finish\s+second|finish\s+third)\b",
            re.I,
        ),
    ),
)

_CATEGORY_BASE_RATE_PRIOR: dict[str, float] = {
    "politics": 0.42,
    "elections": 0.45,
    "economics": 0.38,
    "macro": 0.35,
    "fed": 0.40,
    "sports": 0.45,
    "nfl": 0.40,
    "nba": 0.42,
    "mlb": 0.45,
    "nhl": 0.40,
    "entertainment": 0.30,
    "culture": 0.30,
    "tech": 0.32,
    "ai": 0.35,
    "science": 0.25,
    "weather": 0.30,
    "world": 0.30,
    "geopolitics": 0.28,
}

_PROPER_NOUN_RE = re.compile(r"(?<!^)\b[A-Z][a-z]{2,}\b")
_YEAR_202X_RE = re.compile(r"\b202\d\b")
_NUM_DOLLAR_PCT_RE = re.compile(r"(\$\s*\d|\d+(\.\d+)?\s*%|\b\d+(\.\d+)?\s*(million|billion|trillion|bps)\b)", re.I)

_WORD_TOKEN_RE = re.compile(r"[a-z0-9]+")
_EMBED_CACHE: dict[str, dict[str, float]] = {}
_EMBED_CACHE_MAX = 40_000


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _uniform_hash01(key: str) -> float:
    h = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(h[:8], "big") / float(1 << 64)


def _sigmoid_scalar(z: float) -> float:
    if z >= 40.0:
        return 1.0
    if z <= -40.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-z))


def _logit_scalar(p: float, eps: float = 1e-6) -> float:
    pc = max(eps, min(1.0 - eps, p))
    return math.log(pc / (1.0 - pc))


def _binary_entropy(p: float) -> float:
    pc = max(1e-7, min(1.0 - 1e-7, p))
    return -(pc * math.log2(pc) + (1.0 - pc) * math.log2(1.0 - pc))


def _binary_kl(p: float, q: float) -> float:
    pc = max(1e-5, min(1.0 - 1e-5, p))
    qc = max(1e-5, min(1.0 - 1e-5, q))
    val = pc * math.log(pc / qc) + (1.0 - pc) * math.log((1.0 - pc) / (1.0 - qc))
    return max(0.0, min(8.0, val))


def normalized_text(text: str) -> str:
    """NFKC casefolded word-normalized text matching ``fun_rank.normalized``."""
    if _FUN_RANK_MOD is not None:
        return _FUN_RANK_MOD.normalized(text)
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def _fun_rank_embedding(text: str) -> dict[str, float]:
    """Cached signed-hash embedding identical to ``backend/app/utils/fun_rank.py``."""
    cached = _EMBED_CACHE.get(text)
    if cached is not None:
        return cached
    if _FUN_RANK_MOD is not None:
        emb = _FUN_RANK_MOD.embedding(text)
    else:
        words = normalized_text(text).split()
        if not words:
            emb = {}
        else:
            tokens = ["w:" + w for w in words] + [
                "b:" + a + " " + b for a, b in zip(words, words[1:])
            ]
            chars = ["s:" + w[i : i + 4] for w in words for i in range(len(w) - 3)]
            acc: dict[str, float] = defaultdict(float)
            for term in sorted(set(tokens + chars)):
                ident = int(_sha256_hex(term)[:8], 16)
                acc[str(ident % 8192)] += (1.0 if ident & 8192 else -1.0) * (
                    0.5 if term.startswith("s:") else 1.0
                )
            norm = math.sqrt(sum(v * v for v in acc.values())) or 1.0
            emb = {k: v / norm for k, v in acc.items() if v}
    if len(_EMBED_CACHE) >= _EMBED_CACHE_MAX:
        _EMBED_CACHE.clear()
    _EMBED_CACHE[text] = emb
    return emb


def _unpack_f32(blob: bytes | memoryview | None) -> list[float] | None:
    if not blob:
        return None
    raw = bytes(blob)
    if len(raw) == 0 or len(raw) % 4 != 0:
        return None
    dim = len(raw) // 4
    return list(struct.unpack(f"<{dim}f", raw))


def _safe_float(val: Any, default: float | None = None) -> float | None:
    if val is None:
        return default
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return default
        return f
    except (TypeError, ValueError):
        return default


def _parse_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        val = json.loads(raw)
        if isinstance(val, list):
            return [str(x) for x in val if x is not None]
    except Exception:
        pass
    return []


def _parse_json_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        if isinstance(val, dict):
            return val
    except Exception:
        pass
    return {}


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass
class MarketItem:
    """Unified in-memory view joining ``market_atoms``, ``atom_semantics``, and judgment."""

    atom_id: str
    raw_title: str
    canonical_proposition: str
    source: str = ""
    external_id: str = ""
    parent_group_id: str | None = None
    atom_kind: str = "binary_market"
    rules_text: str | None = None
    category: str | None = None
    llm_sport_category: str | None = None
    p_market: float | None = None
    bid_ask_spread: float | None = None
    lifetime_volume: float | None = None
    volume_24h: float | None = None
    open_interest: float | None = None
    event_linked: int = 0
    outcome_count: int = 0
    field_top2_closeness: float | None = None
    field_entropy: float | None = None
    resolution_date: str | None = None
    days_to_resolution: float | None = None
    is_crypto: int = 0
    is_short_non_will: int = 0
    old_1450_eligible: int = 0
    book_valid: int = 1
    taste_valid: int = 1
    discover_incumbent_score: float | None = None
    discover_quality_class: str | None = None
    discover_story_key: str | None = None
    discover_rank: int | None = None
    discover_rank_pct: float = 0.0
    twin_equivalence_id: str = ""
    entailment_group_id: str = ""
    story_cluster_id: str = ""
    alias_subject_id: str | None = None
    cv_fold: int | None = None
    is_sealed_eval: int = 0

    # Semantics
    primary_entity: str | None = None
    primary_entity_type: str | None = None
    secondary_entity: str | None = None
    geo_anchor: str | None = None
    macro_domain: str | None = None
    life_domain: str | None = None
    predicate_family: str | None = None
    is_arbitrary_line: float | None = None
    familiarity_score: float | None = None
    stakes_score: float | None = None
    vivid_scene_score: float | None = None
    turning_point_score: float | None = None
    opposing_reasons_score: float | None = None
    rooting_interest_score: float | None = None
    novelty_score: float | None = None
    curiosity_score: float | None = None
    conversation_score: float | None = None
    intuition_score: float | None = None
    specificity_score: float | None = None
    surprise_score: float | None = None
    unaided_prior_p: float | None = None
    cached_8_traits_json: str | None = None
    embedding_f32: bytes | None = None

    # Optional judgment metadata (populated on training/eval items)
    judgment_uid: str | None = None
    item_key: str | None = None
    canonical_grade: str | None = None
    ordinal_target: int | None = None
    sample_weight: float = 1.0
    population_regime: str = ""
    surface: str = ""
    slate_id: str = ""
    sampling_propensity: float | None = None

    split_component_id: str = ""
    primary_component_id: str = ""
    snapshot_id: str = ""
    market_id: int | None = None
    snapshot_exported_at: str = ""
    model_version: str = ""
    extra_json: str | None = None

    def effective_key(self) -> str:
        return self.item_key or self.atom_id

    def effective_text(self) -> str:
        parts = [self.canonical_proposition or self.raw_title]
        if self.category:
            parts.append(self.category)
        if self.llm_sport_category:
            parts.append(self.llm_sport_category)
        return " ".join(p.strip() for p in parts if p and p.strip())

    def normalized_title(self) -> str:
        return normalized_text(self.canonical_proposition or self.raw_title)

    def effective_subject_id(self) -> str:
        if self.alias_subject_id:
            return self.alias_subject_id
        return self.story_cluster_id or self.atom_id

    @classmethod
    def from_mapping(cls, row: Mapping[str, Any]) -> "MarketItem":
        def get(k: str, default: Any = None) -> Any:
            return row[k] if k in row else default

        atom_id = str(get("atom_id", ""))
        raw_title = str(get("raw_title") or get("canonical_proposition") or "")
        canon = str(get("canonical_proposition") or raw_title)
        return cls(
            atom_id=atom_id,
            raw_title=raw_title,
            canonical_proposition=canon,
            snapshot_id=str(get("snapshot_id") or ""),
            market_id=get("market_id"),
            snapshot_exported_at=str(get("snapshot_exported_at") or ""),
            model_version=str(get("model_version") or ""),
            extra_json=get("extra_json"),
            source=str(get("source") or ""),
            external_id=str(get("external_id") or ""),
            parent_group_id=get("parent_group_id"),
            atom_kind=str(get("atom_kind") or "binary_market"),
            rules_text=get("rules_text"),
            category=get("category"),
            llm_sport_category=get("llm_sport_category"),
            p_market=_safe_float(get("p_market")),
            bid_ask_spread=_safe_float(get("bid_ask_spread")),
            lifetime_volume=_safe_float(get("lifetime_volume")),
            volume_24h=_safe_float(get("volume_24h")),
            open_interest=_safe_float(get("open_interest")),
            event_linked=int(get("event_linked") or 0),
            outcome_count=int(get("outcome_count") or 0),
            field_top2_closeness=_safe_float(get("field_top2_closeness")),
            field_entropy=_safe_float(get("field_entropy")),
            resolution_date=get("resolution_date"),
            days_to_resolution=_safe_float(get("days_to_resolution")),
            is_crypto=int(get("is_crypto") or 0),
            is_short_non_will=int(get("is_short_non_will") or 0),
            old_1450_eligible=int(get("old_1450_eligible") or 0),
            book_valid=int(get("book_valid") if get("book_valid") is not None else 1),
            taste_valid=int(get("taste_valid") if get("taste_valid") is not None else 1),
            discover_incumbent_score=_safe_float(get("discover_incumbent_score")),
            discover_quality_class=get("discover_quality_class"),
            discover_story_key=get("discover_story_key"),
            discover_rank=int(get("discover_rank")) if get("discover_rank") is not None else None,
            discover_rank_pct=float(_safe_float(get("discover_rank_pct"), 0.0) or 0.0),
            twin_equivalence_id=str(get("twin_equivalence_id") or atom_id),
            entailment_group_id=str(get("entailment_group_id") or atom_id),
            story_cluster_id=str(get("story_cluster_id") or atom_id),
            alias_subject_id=get("alias_subject_id"),
            cv_fold=int(get("cv_fold")) if get("cv_fold") is not None else None,
            is_sealed_eval=int(get("is_sealed_eval") or 0),
            primary_entity=get("primary_entity"),
            primary_entity_type=get("primary_entity_type"),
            secondary_entity=get("secondary_entity"),
            geo_anchor=get("geo_anchor"),
            macro_domain=get("macro_domain"),
            life_domain=get("life_domain"),
            predicate_family=get("predicate_family"),
            is_arbitrary_line=_safe_float(get("is_arbitrary_line")),
            familiarity_score=_safe_float(get("familiarity_score")),
            stakes_score=_safe_float(get("stakes_score")),
            vivid_scene_score=_safe_float(get("vivid_scene_score")),
            turning_point_score=_safe_float(get("turning_point_score")),
            opposing_reasons_score=_safe_float(get("opposing_reasons_score")),
            rooting_interest_score=_safe_float(get("rooting_interest_score")),
            novelty_score=_safe_float(get("novelty_score")),
            curiosity_score=_safe_float(get("curiosity_score")),
            conversation_score=_safe_float(get("conversation_score")),
            intuition_score=_safe_float(get("intuition_score")),
            specificity_score=_safe_float(get("specificity_score")),
            surprise_score=_safe_float(get("surprise_score")),
            unaided_prior_p=_safe_float(get("unaided_prior_p")),
            cached_8_traits_json=get("cached_8_traits_json"),
            embedding_f32=bytes(get("embedding_f32")) if get("embedding_f32") else None,
            judgment_uid=get("judgment_uid"),
            item_key=get("item_key"),
            canonical_grade=get("canonical_grade"),
            ordinal_target=int(get("ordinal_target")) if get("ordinal_target") is not None else None,
            sample_weight=float(_safe_float(get("sample_weight"), 1.0) or 1.0),
            population_regime=str(get("population_regime") or ""),
            surface=str(get("surface") or ""),
            slate_id=str(get("slate_id") or ""),
            sampling_propensity=_safe_float(get("sampling_propensity")),
        )


@dataclass
class PairwisePair:
    """Single-market pairwise preference ``winner`` > ``loser``."""

    judgment_uid: str
    winner: MarketItem
    loser: MarketItem
    weight: float = 1.0
    story_cluster_id: str = ""
    cv_fold: int | None = None


@dataclass
class ScoreOutput:
    """Unified prediction record returned by every ranking model."""

    atom_id: str
    item_key: str
    utility_score: float
    p_playable: float | None
    p_great_given_playable: float | None
    p_great: float
    predicted_grade: str
    blind_spot_score: float
    raw_logit_playable: float = 0.0
    raw_logit_great_cond: float = 0.0
    model_id: str = ""
    story_cluster_id: str = ""
    entailment_group_id: str = ""
    alias_subject_id: str | None = None
    macro_domain: str | None = None
    llm_sport_category: str | None = None
    primary_entity: str | None = None
    predicate_family: str | None = None
    discover_rank_pct: float = 0.0
    old_1450_eligible: int = 0
    split_component_id: str = ""
    primary_component_id: str = ""


def _compute_blind_spot_score(p_great: float, item: MarketItem) -> float:
    """High-appeal sleepers buried deep in Discover (rank_pct close to 0) score highest.

    Convention: ``discover_rank_pct == 1.0`` is Discover #1, ``0.0`` is unranked / buried.
    """
    rank_pct = max(0.0, min(1.0, item.discover_rank_pct))
    return float(p_great * ((1.0 - rank_pct) ** 2))


def populate_discover_rank_pcts(items: Sequence[MarketItem], total_ranked: int | None = None) -> None:
    """Populate ``discover_rank_pct`` in place from ``discover_rank`` (1.0 = top, 0.0 = unranked)."""
    ranked = [it.discover_rank for it in items if it.discover_rank is not None and it.discover_rank > 0]
    denom = float(max(1, (total_ranked if total_ranked is not None else (max(ranked) if ranked else 1)) - 1))
    for it in items:
        if it.discover_rank is not None and it.discover_rank > 0 and (it.discover_incumbent_score or 0.0) > 0.0:
            it.discover_rank_pct = max(0.0, min(1.0, 1.0 - (it.discover_rank - 1) / denom))
        else:
            it.discover_rank_pct = 0.0


# ---------------------------------------------------------------------------
# Data loader
# ---------------------------------------------------------------------------

_ATOM_SELECT_COLS = """
    ma.snapshot_id, ma.market_id, sem.model_version, sem.extra_json,
    (SELECT exported_at FROM catalog_snapshots cs WHERE cs.snapshot_id=ma.snapshot_id) AS snapshot_exported_at,
    ma.atom_id, ma.source, ma.external_id, ma.parent_group_id, ma.atom_kind,
    ma.raw_title, ma.canonical_proposition, ma.rules_text, ma.category,
    ma.llm_sport_category, ma.p_market, ma.bid_ask_spread, ma.lifetime_volume,
    ma.volume_24h, ma.open_interest, ma.event_linked, ma.outcome_count,
    ma.field_top2_closeness, ma.field_entropy, ma.resolution_date,
    ma.days_to_resolution, ma.is_crypto, ma.is_short_non_will,
    ma.old_1450_eligible, ma.book_valid, ma.taste_valid,
    ma.discover_incumbent_score, ma.discover_quality_class,
    ma.discover_story_key, ma.discover_rank, ma.twin_equivalence_id,
    ma.entailment_group_id, ma.story_cluster_id, ma.alias_subject_id,
    ma.cv_fold, ma.is_sealed_eval,
    sem.primary_entity, sem.primary_entity_type, sem.secondary_entity,
    sem.geo_anchor, sem.macro_domain, sem.life_domain, sem.predicate_family,
    sem.is_arbitrary_line, sem.familiarity_score, sem.stakes_score,
    sem.vivid_scene_score, sem.turning_point_score, sem.opposing_reasons_score,
    sem.rooting_interest_score, sem.novelty_score, sem.curiosity_score,
    sem.conversation_score, sem.intuition_score, sem.specificity_score,
    sem.surprise_score, sem.unaided_prior_p, sem.cached_8_traits_json,
    sem.embedding_f32
"""


def fetch_atoms_by_ids(conn: sqlite3.Connection, atom_ids: Sequence[str]) -> dict[str, MarketItem]:
    """Batch-fetch joined ``market_atoms`` + ``atom_semantics`` rows."""
    unique_ids = sorted(set(a for a in atom_ids if a))
    if not unique_ids:
        return {}
    blocked, roots = story_components(conn)
    subjects = primary_subjects(conn, blocked)
    out: dict[str, MarketItem] = {}
    chunk_size = 800
    for i in range(0, len(unique_ids), chunk_size):
        chunk = unique_ids[i : i + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        sql = (
            f"SELECT {_ATOM_SELECT_COLS} FROM market_atoms ma "
            f"LEFT JOIN atom_semantics sem ON sem.atom_id = ma.atom_id "
            f"WHERE ma.is_sealed_eval=0 AND ma.atom_id IN ({placeholders})"
        )
        cursor = conn.execute(sql, chunk)
        columns = [col[0] for col in cursor.description]
        for row in cursor:
            d = dict(zip(columns, row))
            if d["story_cluster_id"] in blocked:
                continue
            item = MarketItem.from_mapping(d)
            item.split_component_id = roots[item.story_cluster_id]
            item.primary_component_id = subjects.get(item.atom_id, "")
            out[item.atom_id] = item
    return out


def fetch_catalog_atoms(
    conn: sqlite3.Connection,
    *,
    book_valid_only: bool = True,
    taste_valid_only: bool = True,
    include_sealed: bool = False,
) -> list[MarketItem]:
    """Load catalog atoms joined with ``atom_semantics``."""
    clauses: list[str] = []
    if book_valid_only:
        clauses.append("ma.book_valid = 1")
    if taste_valid_only:
        clauses.append("ma.taste_valid = 1")
    if include_sealed:
        raise ValueError("Development ranking cannot read the sealed vault")
    clauses.append("ma.is_sealed_eval = 0")
    blocked, roots = story_components(conn)
    subjects = primary_subjects(conn, blocked)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        f"SELECT {_ATOM_SELECT_COLS} FROM market_atoms ma "
        f"LEFT JOIN atom_semantics sem ON sem.atom_id = ma.atom_id "
        f"{where_sql}"
    )
    items: list[MarketItem] = []
    cursor = conn.execute(sql)
    columns = [col[0] for col in cursor.description]
    for row in cursor:
        d = dict(zip(columns, row))
        if d["story_cluster_id"] not in blocked:
            item = MarketItem.from_mapping(d)
            item.split_component_id = roots[item.story_cluster_id]
            item.primary_component_id = subjects.get(item.atom_id, "")
            items.append(item)
    total_ranked_row = conn.execute(
        "SELECT MAX(discover_rank) FROM market_atoms WHERE is_sealed_eval=0 AND discover_rank IS NOT NULL"
    ).fetchone()
    total_ranked = int(total_ranked_row[0]) if total_ranked_row and total_ranked_row[0] else None
    populate_discover_rank_pcts(items, total_ranked=total_ranked)
    return items


def load_training_dataset(
    conn: sqlite3.Connection,
    *,
    include_sealed: bool = False,
    grader_id: str | None = None,
    include_completed_refit: bool = False,
) -> dict[str, Any]:
    """Load founder judgments joined to ``market_atoms`` and ``atom_semantics``.

    Filters ``is_founder = 1``, separates ``ordinal_5`` from ``pairwise_pref``,
    excludes ``label_claim`` / ``claim_truth_excluded`` / ``group_vs_single`` and
    repeat swaps. This training loader never reads sealed judgments.
    """
    from .grade_checks import eligible_judgments

    if include_sealed:
        raise ValueError("Training on the sealed vault is forbidden")
    conn.row_factory = sqlite3.Row
    if include_completed_refit and not grader_id:
        raise ValueError("Refitting on completed batches requires an exact grader")
    rows = conn.execute(
        """
        SELECT *
        FROM unified_judgments
        WHERE is_founder = 1
          AND judgment_type IN ('ordinal_5', 'pairwise_pref')
          AND target_kind = 'single_atom' AND surface != 'label_claim'
          AND target_kind != 'claim'
          AND judgment_type != 'claim_truth_excluded'
          AND judgment_type != 'label_claim'
          AND is_repeat_swap = 0
          AND is_sealed_eval = 0
          AND (retrospective_cv_only = 1 OR ?)
          AND (? IS NULL OR grader_id = ?)
        ORDER BY graded_at, judgment_uid
        """, (int(include_completed_refit), grader_id, grader_id)
    ).fetchall()

    needed_atom_ids: list[str] = []
    parsed_rows: list[tuple[dict[str, Any], list[str], list[str]]] = []
    for r in rows:
        d = {k: r[k] for k in r.keys()}
        left_ids = _parse_json_list(d.get("atom_ids_json"))
        right_ids = _parse_json_list(d.get("right_atom_ids_json"))
        parsed_rows.append((d, left_ids, right_ids))
        needed_atom_ids.extend(left_ids)
        needed_atom_ids.extend(right_ids)

    atom_map = fetch_atoms_by_ids(conn, needed_atom_ids)
    rejected: Counter[str] = Counter()
    eligible = eligible_judgments(
        (row for row in parsed_rows if row[0]["retrospective_cv_only"] == 1),
        atom_map, grader_id=grader_id, rejection_counts=rejected,
    )
    if include_completed_refit:
        from .grade_checks import eligible_refit_judgments
        from .prospective import completed_for_refit

        extra = eligible_refit_judgments(
            [row for row in parsed_rows if row[0]["retrospective_cv_only"] == 0],
            atom_map, grader_id=grader_id, assigned_uids=completed_for_refit(conn, grader_id),
            rejection_counts=rejected,
        )
        seen = {tuple(sorted(l + r)) for _, l, r in eligible}
        for entry in extra:
            target = tuple(sorted(entry[1] + entry[2]))
            if target not in seen:
                eligible.append(entry)
                seen.add(target)
            else:
                rejected["duplicate_target"] += 1
    parsed_rows = eligible
    total_ranked_row = conn.execute(
        "SELECT MAX(discover_rank) FROM market_atoms WHERE is_sealed_eval=0 AND discover_rank IS NOT NULL"
    ).fetchone()
    total_ranked = int(total_ranked_row[0]) if total_ranked_row and total_ranked_row[0] else None
    populate_discover_rank_pcts(list(atom_map.values()), total_ranked=total_ranked)

    ordinal_items: list[MarketItem] = []
    pairwise_pairs: list[PairwisePair] = []
    skipped_missing_atom = 0
    skipped_sealed_atom = 0
    skipped_non_decisive_pair = 0

    for d, left_ids, right_ids in parsed_rows:
        jtype = d["judgment_type"]
        tkind = d["target_kind"]
        if jtype == "ordinal_5" and tkind == "single_atom":
            if not left_ids or left_ids[0] not in atom_map:
                skipped_missing_atom += 1
                continue
            base = atom_map[left_ids[0]]
            if not include_sealed and base.is_sealed_eval:
                skipped_sealed_atom += 1
                continue
            item = MarketItem(**{**base.__dict__})
            item.judgment_uid = d["judgment_uid"]
            item.item_key = d["item_key"]
            item.canonical_grade = str(d["canonical_grade"] or "").lower()
            item.ordinal_target = int(d["ordinal_target"]) if d["ordinal_target"] is not None else None
            item.sample_weight = float(_safe_float(d.get("sample_weight"), 1.0) or 1.0)
            item.population_regime = str(d.get("population_regime") or "")
            item.surface = str(d.get("surface") or "")
            item.slate_id = str(d.get("slate_id") or "")
            item.sampling_propensity = _safe_float(d.get("sampling_propensity"))
            ordinal_items.append(item)
        elif jtype == "pairwise_pref" and tkind == "single_atom":
            if len(left_ids) != 1 or len(right_ids) != 1:
                skipped_non_decisive_pair += 1
                continue
            aid_l, aid_r = left_ids[0], right_ids[0]
            if aid_l == aid_r or aid_l not in atom_map or aid_r not in atom_map:
                skipped_missing_atom += 1
                continue
            item_l, item_r = atom_map[aid_l], atom_map[aid_r]
            if not include_sealed and (item_l.is_sealed_eval or item_r.is_sealed_eval):
                skipped_sealed_atom += 1
                continue
            ans = str(d.get("canonical_grade") or d.get("raw_grade") or "").strip().lower()
            if ans not in {"left", "right", "a", "b"}:
                skipped_non_decisive_pair += 1
                continue
            if ans in {"right", "b"}:
                winner, loser = item_r, item_l
            else:
                winner, loser = item_l, item_r
            pairwise_pairs.append(
                PairwisePair(
                    judgment_uid=d["judgment_uid"],
                    winner=winner,
                    loser=loser,
                    weight=float(_safe_float(d.get("sample_weight"), 1.0) or 1.0),
                    story_cluster_id=str(d.get("story_cluster_id") or winner.story_cluster_id),
                    cv_fold=int(d["cv_fold"]) if d.get("cv_fold") is not None else None,
                )
            )

    grade_counts = Counter(it.canonical_grade for it in ordinal_items)
    return {
        "items": ordinal_items,
        "pairs": pairwise_pairs,
        "atom_map": atom_map,
        "stats": {
            "rejections": dict(rejected),
            "ordinal_count": len(ordinal_items),
            "pairwise_count": len(pairwise_pairs),
            "grade_counts": dict(grade_counts),
            "unique_clusters": len({it.story_cluster_id for it in ordinal_items}),
            "skipped_missing_atom": skipped_missing_atom,
            "skipped_sealed_atom": skipped_sealed_atom,
            "skipped_non_decisive_pair": skipped_non_decisive_pair,
            "include_sealed": include_sealed,
        },
    }


# ---------------------------------------------------------------------------
# Base interface & baselines
# ---------------------------------------------------------------------------


class BaseRanker:
    """Common interface for all standalone single-market rankers."""

    model_id: str = "Base"

    def fit(
        self,
        train_items: Sequence[MarketItem],
        pairwise_pairs: Sequence[PairwisePair] | None = None,
    ) -> "BaseRanker":
        raise NotImplementedError

    def predict(self, items: Sequence[MarketItem]) -> list[ScoreOutput]:
        raise NotImplementedError


class B0_Random(BaseRanker):
    """Deterministic SHA-256 seeded uniform scorer."""

    model_id = "B0_Random"

    def __init__(self, seed: str = "bainluck-b0-v1") -> None:
        self.seed = seed

    def fit(
        self,
        train_items: Sequence[MarketItem],
        pairwise_pairs: Sequence[PairwisePair] | None = None,
    ) -> "B0_Random":
        return self

    def predict(self, items: Sequence[MarketItem]) -> list[ScoreOutput]:
        out: list[ScoreOutput] = []
        for it in items:
            u = _uniform_hash01(f"{self.seed}:{it.effective_key()}")
            grade = "great" if u >= 0.8 else ("keep" if u >= 0.4 else "dull")
            out.append(
                ScoreOutput(
                    atom_id=it.atom_id,
                    item_key=it.effective_key(),
                    utility_score=u,
                    p_playable=u,
                    p_great_given_playable=u,
                    p_great=u * u,
                    predicted_grade=grade,
                    blind_spot_score=_compute_blind_spot_score(u * u, it),
                    model_id=self.model_id,
                    story_cluster_id=it.story_cluster_id,
                    split_component_id=it.split_component_id,
                    primary_component_id=it.primary_component_id,
                    entailment_group_id=it.entailment_group_id,
                    alias_subject_id=it.alias_subject_id,
                    macro_domain=it.macro_domain,
                    llm_sport_category=it.llm_sport_category,
                    primary_entity=it.primary_entity,
                    predicate_family=it.predicate_family,
                    discover_rank_pct=it.discover_rank_pct,
                    old_1450_eligible=it.old_1450_eligible,
                )
            )
        return out


class B1_Discover_Incumbent(BaseRanker):
    """Uses ``discover_incumbent_score`` from ``market_atoms`` (0 if suppressed)."""

    model_id = "B1_Discover_Incumbent"

    def __init__(self) -> None:
        self._scale_max: float = 100.0

    def fit(
        self,
        train_items: Sequence[MarketItem],
        pairwise_pairs: Sequence[PairwisePair] | None = None,
    ) -> "B1_Discover_Incumbent":
        vals = [
            float(it.discover_incumbent_score)
            for it in train_items
            if it.discover_incumbent_score is not None and it.discover_incumbent_score > 0
        ]
        if vals:
            vals.sort()
            self._scale_max = max(1.0, vals[int(0.95 * (len(vals) - 1))])
        return self

    @staticmethod
    def input_state(it: MarketItem) -> dict:
        """Observe input availability independently of the baseline's zero fallback."""
        qcls = (it.discover_quality_class or "").strip().lower()
        value = it.discover_incumbent_score
        if value is None:
            state = "missing"
        elif value == 0:
            state = "zero"
        else:
            state = "negative" if value < 0 else "positive"
        return {
            "input": state,
            "suppressed": qcls in {"suppressed", "blocked", "invalid", "excluded", "dropped"},
        }

    def predict(self, items: Sequence[MarketItem]) -> list[ScoreOutput]:
        out: list[ScoreOutput] = []
        for it in items:
            status = self.input_state(it)
            raw = float(it.discover_incumbent_score or 0.0)
            if raw <= 0.0 or status["suppressed"]:
                score = 0.0
                norm = 0.0
            else:
                score = raw
                norm = max(0.0, min(1.0, raw / max(self._scale_max, 1.0)))
            grade = "great" if norm >= 0.75 else ("keep" if norm >= 0.35 else "dull")
            out.append(
                ScoreOutput(
                    atom_id=it.atom_id,
                    item_key=it.effective_key(),
                    utility_score=score,
                    p_playable=norm,
                    p_great_given_playable=norm,
                    p_great=norm * norm,
                    predicted_grade=grade,
                    blind_spot_score=_compute_blind_spot_score(norm * norm, it),
                    model_id=self.model_id,
                    story_cluster_id=it.story_cluster_id,
                    split_component_id=it.split_component_id,
                    primary_component_id=it.primary_component_id,
                    entailment_group_id=it.entailment_group_id,
                    alias_subject_id=it.alias_subject_id,
                    macro_domain=it.macro_domain,
                    llm_sport_category=it.llm_sport_category,
                    primary_entity=it.primary_entity,
                    predicate_family=it.predicate_family,
                    discover_rank_pct=it.discover_rank_pct,
                    old_1450_eligible=it.old_1450_eligible,
                )
            )
        return out


class B2_FunRank_Hashed(BaseRanker):
    """Faithful wrapper mirroring ``backend/app/utils/fun_rank.py`` signed hashing.

    Uses 8192 buckets (word + bigram + char 4-gram), L2-regularized binary
    logistic regression on ``y = float(grade == "great")`` plus pairwise
    preference pairs (difference vectors), matching ``fun_rank.fit`` math
    without rejecting keys via ``fun_rank.practice(key)``.
    """

    model_id = "B2_FunRank_Hashed"

    def __init__(self, *, steps: int = 60, lr: float = 0.35, l2: float = 0.04) -> None:
        self.steps = steps
        self.lr = lr
        self.l2 = l2
        self.weights: dict[str, float] = {"intercept": 0.0}

    @staticmethod
    def _vectorize(item: MarketItem) -> dict[str, float]:
        v: dict[str, float] = {}
        title = item.canonical_proposition or item.raw_title
        for k, x in _fun_rank_embedding(title).items():
            v["t" + k] = 2.5 * x
        if item.rules_text:
            for k, x in _fun_rank_embedding(item.rules_text).items():
                v["r" + k] = 1.25 * x
        if item.p_market is not None and 0.0 < item.p_market < 1.0:
            v["p"] = item.p_market - 0.5
            v["edge"] = abs(item.p_market - 0.5) - 0.25
        return v

    def fit(
        self,
        train_items: Sequence[MarketItem],
        pairwise_pairs: Sequence[PairwisePair] | None = None,
    ) -> "B2_FunRank_Hashed":
        # The stack probe must never see selection into a partially characterized pool.
        _check_training(train_items, pairwise_pairs or ())
        valid_items = [it for it in train_items if it.canonical_grade]
        if not valid_items:
            self.weights = {"intercept": 0.0}
            return self

        examples: list[tuple[dict[str, float], float]] = []
        n_great = 0
        for it in valid_items:
            y = 1.0 if (it.canonical_grade or "").lower() == "great" else 0.0
            n_great += int(y)
            vec = self._vectorize(it)
            vec["intercept"] = 1.0
            examples.append((vec, y))

        if pairwise_pairs:
            for pair in pairwise_pairs:
                if pair.winner.story_cluster_id and pair.winner.story_cluster_id == pair.loser.story_cluster_id:
                    continue
                vw = self._vectorize(pair.winner)
                vl = self._vectorize(pair.loser)
                diff = dict(vw)
                for k, x in vl.items():
                    diff[k] = diff.get(k, 0.0) - x
                examples.append((diff, 1.0))

        n = len(examples)
        n_not = len(valid_items) - n_great
        w: dict[str, float] = {
            "intercept": math.log((1.0 + n_great) / (1.0 + n_not))
        }
        # Same batch updates in sparse form for nested cross-fitting.
        if _HAS_SCIPY and _HAS_NUMPY:
            cols = {"intercept": 0}
            indices, data, offsets = [], [], [0]
            for row, _ in examples:
                for key, val in row.items():
                    indices.append(cols.setdefault(key, len(cols)))
                    data.append(val)
                offsets.append(len(data))
            matrix = sparse.csr_matrix((data, indices, offsets), shape=(n, len(cols)))
            yvec = np.array([y for _, y in examples])
            weights = np.zeros(len(cols))
            weights[0] = w["intercept"]
            for _ in range(self.steps):
                pred = 1 / (1 + np.exp(-np.clip(matrix @ weights, -50, 50)))
                gradient = matrix.T @ (yvec - pred) / n
                gradient[1:] -= self.l2 * weights[1:]
                weights += self.lr * gradient
            self.weights = dict(zip(cols, weights.tolist()))
            return self
        # Exact batch gradient descent loop mirroring fun_rank.fit
        for _ in range(self.steps):
            grad: dict[str, float] = defaultdict(float)
            for v, y in examples:
                z = 0.0
                for k, x in v.items():
                    wk = w.get(k)
                    if wk:
                        z += wk * x
                delta = y - _sigmoid_scalar(z)
                for k, x in v.items():
                    grad[k] += delta * x
            for k, g in grad.items():
                penalty = 0.0 if k == "intercept" else self.l2 * w.get(k, 0.0)
                w[k] = w.get(k, 0.0) + self.lr * (g / n - penalty)
        self.weights = w
        return self

    def decision_function(self, item: MarketItem) -> float:
        v = self._vectorize(item)
        z = self.weights.get("intercept", 0.0)
        for k, x in v.items():
            wk = self.weights.get(k)
            if wk:
                z += wk * x
        return z

    def _score_item(self, item: MarketItem) -> float:
        return _sigmoid_scalar(self.decision_function(item))

    def predict(self, items: Sequence[MarketItem]) -> list[ScoreOutput]:
        out: list[ScoreOutput] = []
        for it in items:
            p = self._score_item(it)
            grade = "great" if p >= 0.45 else ("keep" if p >= 0.22 else "dull")
            out.append(
                ScoreOutput(
                    atom_id=it.atom_id,
                    item_key=it.effective_key(),
                    utility_score=p,
                    # This baseline fits only Great vs the rest. The
                    # stack's separate playable probe is a different fit.
                    p_playable=None,
                    p_great_given_playable=None,
                    p_great=p,
                    predicted_grade=grade,
                    blind_spot_score=_compute_blind_spot_score(p, it),
                    raw_logit_great_cond=_logit_scalar(p),
                    model_id=self.model_id,
                    story_cluster_id=it.story_cluster_id,
                    split_component_id=it.split_component_id,
                    primary_component_id=it.primary_component_id,
                    entailment_group_id=it.entailment_group_id,
                    alias_subject_id=it.alias_subject_id,
                    macro_domain=it.macro_domain,
                    llm_sport_category=it.llm_sport_category,
                    primary_entity=it.primary_entity,
                    predicate_family=it.predicate_family,
                    discover_rank_pct=it.discover_rank_pct,
                    old_1450_eligible=it.old_1450_eligible,
                )
            )
        return out


# ---------------------------------------------------------------------------
# E1_SingleStack: TF-IDF + SVD, OOF semantic probes, rich features,
# Two-Head + Joint Bradley-Terry logistic regression + Platt calibration
# ---------------------------------------------------------------------------


def _tokenize_tfidf(text: str) -> Counter[str]:
    """Word 1-2 grams + char 3-5 grams inside normalized words."""
    norm = normalized_text(text)
    words = _WORD_TOKEN_RE.findall(norm)
    counts: Counter[str] = Counter()
    for w in words:
        counts[f"w:{w}"] += 1
    for a, b in zip(words, words[1:]):
        counts[f"b:{a}_{b}"] += 1
    for w in words:
        wl = len(w)
        if wl >= 3:
            padded = f"<{w}>"
            pl = len(padded)
            for n in (3, 4, 5):
                if pl >= n:
                    for i in range(pl - n + 1):
                        counts[f"c{n}:{padded[i:i+n]}"] += 1
    return counts


class _TfidfSvdEncoder:
    """Sublinear TF-IDF (word 1-2 + char 3-5) with truncated SVD projection."""

    def __init__(self, *, max_features: int = 12000, n_components: int = 48) -> None:
        self.max_features = max_features
        self.n_components = n_components
        self.vocab: dict[str, int] = {}
        self.idf: list[float] = []
        self._vt: Any = None  # shape (k, V)
        self.k_actual: int = 0

    def fit(self, texts: Sequence[str]) -> Any:
        n_docs = len(texts)
        if n_docs == 0:
            return None
        doc_tokens = [_tokenize_tfidf(t) for t in texts]
        df: Counter[str] = Counter()
        for c in doc_tokens:
            for term in c.keys():
                df[term] += 1
        # Keep terms in >=1 doc (prefer >=2 when corpus is large enough), capped at max_features
        min_df = 2 if n_docs >= 40 else 1
        candidates = [(t, f) for t, f in df.items() if f >= min_df]
        if len(candidates) < 20:
            candidates = list(df.items())
        candidates.sort(key=lambda kv: (-kv[1], kv[0]))
        candidates = candidates[: self.max_features]
        self.vocab = {t: idx for idx, (t, _) in enumerate(candidates)}
        self.idf = [math.log((1.0 + n_docs) / (1.0 + f)) + 1.0 for _, f in candidates]

        mat = self._build_matrix_from_tokens(doc_tokens)
        if _HAS_SCIPY and _HAS_NUMPY and sparse is not None and svds is not None:
            v_dim = len(self.vocab)
            k = min(self.n_components, n_docs - 1, v_dim - 1)
            if k >= 2:
                try:
                    u, s, vt = svds(mat, k=k, random_state=0)
                    order = np.argsort(-s)
                    s = s[order]
                    vt = vt[order]
                    u = u[:, order]
                    # Deterministic sign convention
                    for j in range(k):
                        idx = int(np.argmax(np.abs(vt[j])))
                        if vt[j, idx] < 0:
                            vt[j] *= -1.0
                            u[:, j] *= -1.0
                    self._vt = vt.astype(np.float64)
                    self.k_actual = k
                except Exception:
                    self._vt = None
                    self.k_actual = 0
        return mat

    def _build_matrix_from_tokens(self, doc_tokens: Sequence[Counter[str]]) -> Any:
        n_docs = len(doc_tokens)
        v_dim = len(self.vocab)
        if _HAS_SCIPY and _HAS_NUMPY and sparse is not None:
            rows: list[int] = []
            cols: list[int] = []
            data: list[float] = []
            for r_idx, counts in enumerate(doc_tokens):
                sq = 0.0
                entries: list[tuple[int, float]] = []
                for term, tf in counts.items():
                    c_idx = self.vocab.get(term)
                    if c_idx is None:
                        continue
                    w = (1.0 + math.log(tf)) * self.idf[c_idx]
                    entries.append((c_idx, w))
                    sq += w * w
                if sq > 0.0:
                    inv = 1.0 / math.sqrt(sq)
                    for c_idx, w in entries:
                        rows.append(r_idx)
                        cols.append(c_idx)
                        data.append(w * inv)
            return sparse.csr_matrix((data, (rows, cols)), shape=(n_docs, v_dim), dtype=np.float64)
        # Stdlib fallback: list of sparse dicts
        out: list[dict[int, float]] = []
        for counts in doc_tokens:
            sq = 0.0
            d: dict[int, float] = {}
            for term, tf in counts.items():
                c_idx = self.vocab.get(term)
                if c_idx is None:
                    continue
                w = (1.0 + math.log(tf)) * self.idf[c_idx]
                d[c_idx] = w
                sq += w * w
            if sq > 0.0:
                inv = 1.0 / math.sqrt(sq)
                d = {k: v * inv for k, v in d.items()}
            out.append(d)
        return out

    def transform(self, texts: Sequence[str]) -> Any:
        return self._build_matrix_from_tokens([_tokenize_tfidf(t) for t in texts])

    def project_svd(self, mat: Any, *, keep_dims: int = 16) -> list[list[float]]:
        n_docs = mat.shape[0] if hasattr(mat, "shape") else len(mat)
        if self._vt is None or self.k_actual == 0 or not _HAS_NUMPY:
            return [[0.0] * keep_dims for _ in range(n_docs)]
        proj = mat @ self._vt.T  # (n_docs, k_actual)
        out: list[list[float]] = []
        take = min(keep_dims, self.k_actual)
        for i in range(n_docs):
            row = [float(proj[i, j]) for j in range(take)]
            if take < keep_dims:
                row.extend([0.0] * (keep_dims - take))
            out.append(row)
        return out


def _fit_logistic_sparse_or_dense(
    X: Any,
    y: Sequence[float],
    *,
    l2: float = 1.0,
    sample_weights: Sequence[float] | None = None,
) -> tuple[Any, float]:
    """L2-regularized binary logistic regression returning ``(weights, bias)``."""
    n = len(y)
    if n == 0:
        d = X.shape[1] if hasattr(X, "shape") else 0
        return (np.zeros(d, dtype=np.float64) if _HAS_NUMPY else {}), 0.0

    y_arr = np.asarray(y, dtype=np.float64) if _HAS_NUMPY else list(y)
    if sample_weights is None:
        sw = np.ones(n, dtype=np.float64) if _HAS_NUMPY else [1.0] * n
    else:
        sw = np.asarray(sample_weights, dtype=np.float64) if _HAS_NUMPY else list(sample_weights)

    w_sum = float(sum(sw)) or 1.0
    pos = float(sum(wi * yi for wi, yi in zip(sw, y_arr)))
    b0 = math.log((pos + 1.0) / (w_sum - pos + 1.0))

    if _HAS_NUMPY and _HAS_SCIPY and minimize is not None and hasattr(X, "shape"):
        d = X.shape[1]
        is_sp = sparse.issparse(X)
        if d == 0:
            return np.zeros(0, dtype=np.float64), b0
        params0 = np.zeros(d + 1, dtype=np.float64)
        params0[-1] = b0

        def obj(params: Any) -> tuple[float, Any]:
            w = params[:-1]
            b = params[-1]
            z = (X @ w) + b
            zc = np.clip(z, -40.0, 40.0)
            p = 1.0 / (1.0 + np.exp(-zc))
            # Stable log loss
            loss_vec = np.logaddexp(0.0, z) - y_arr * z
            loss = float(np.sum(sw * loss_vec) / w_sum + 0.5 * l2 * np.dot(w, w))
            err = sw * (p - y_arr) / w_sum
            if is_sp:
                grad_w = np.asarray(X.T @ err).ravel() + l2 * w
            else:
                grad_w = (X.T @ err) + l2 * w
            grad_b = float(np.sum(err))
            grad = np.empty(d + 1, dtype=np.float64)
            grad[:-1] = grad_w
            grad[-1] = grad_b
            return loss, grad

        res = minimize(obj, params0, method="L-BFGS-B", jac=True, options={"maxiter": 200})
        return res.x[:-1].copy(), float(res.x[-1])

    # Preserve dense column positions when the optional solver is absent.
    # The sparse optimizer otherwise ignores every dense training row.
    dense = not isinstance(X[0], dict)
    if dense:
        width = len(X[0])
        X = [{j: float(x) for j, x in enumerate(row) if x} for row in X]
    w_dict: dict[int, float] = {}
    b = b0
    lr = 0.5
    if dense:
        # Bound the logistic Hessian by the weighted mean squared row norm,
        # including the intercept. Correlated tabular columns can be large.
        norm2 = sum(wi * sum(x*x for x in row.values()) for wi, row in zip(sw, X))
        lr = min(lr, 1.0 / (l2 + 0.25 * (1.0 + norm2 / w_sum)))
    for _ in range(80):
        grad_w: dict[int, float] = defaultdict(float)
        grad_b = 0.0
        for row, yi, wi in zip(X, y_arr, sw):
            if isinstance(row, dict):
                z = b + sum(w_dict.get(k, 0.0) * v for k, v in row.items())
                err = wi * (_sigmoid_scalar(z) - yi) / w_sum
                for k, v in row.items():
                    grad_w[k] += err * v
                grad_b += err
        for k, g in grad_w.items():
            w_dict[k] = w_dict.get(k, 0.0) - lr * (g + l2 * w_dict.get(k, 0.0))
        b -= lr * grad_b
    if dense:
        return [w_dict.get(j, 0.0) for j in range(width)], b
    return w_dict, b


def _predict_logit(X: Any, w: Any, b: float) -> list[float]:
    if _HAS_NUMPY and hasattr(X, "shape") and isinstance(w, np.ndarray):
        if X.shape[0] == 0:
            return []
        z = (X @ w) + b
        return [float(v) for v in np.asarray(z).ravel()]
    out: list[float] = []
    for row in X:
        if isinstance(row, dict):
            z = b + sum(w.get(k, 0.0) * v for k, v in row.items())
        else:
            z = b + sum(float(wk) * float(xv) for wk, xv in zip(w, row))
        out.append(float(z))
    return out


def _fit_joint_bt_logistic(
    X_pt: Any,
    y_pt: Sequence[float],
    w_pt: Sequence[float],
    X_pair_diff: Any,
    pair_weights: Sequence[float],
    *,
    l2: float = 1.0,
    pairwise_weight: float = 0.7,
) -> tuple[Any, float]:
    """Fit logistic regression jointly with Bradley-Terry pairwise logistic loss.

    Objective:
        mean_pointwise_bce + pairwise_weight * mean_pairwise_bt_loss + 0.5 * l2 * ||w||^2
    """
    n_pt = len(y_pt)
    n_pr = len(pair_weights)
    if n_pt == 0 and n_pr == 0:
        d = X_pt.shape[1] if hasattr(X_pt, "shape") else 0
        return (np.zeros(d, dtype=np.float64) if _HAS_NUMPY else [0.0] * d), 0.0
    if n_pr == 0:
        return _fit_logistic_sparse_or_dense(X_pt, y_pt, l2=l2, sample_weights=w_pt)

    if _HAS_NUMPY and _HAS_SCIPY and minimize is not None:
        Xp = np.asarray(X_pt, dtype=np.float64)
        yp = np.asarray(y_pt, dtype=np.float64)
        wp = np.asarray(w_pt, dtype=np.float64) if len(w_pt) else np.ones(n_pt, dtype=np.float64)
        wp_sum = float(np.sum(wp)) or 1.0
        Xd = np.asarray(X_pair_diff, dtype=np.float64)
        wpr = np.asarray(pair_weights, dtype=np.float64)
        wpr_sum = float(np.sum(wpr)) or 1.0
        d = Xp.shape[1] if n_pt > 0 else Xd.shape[1]

        pos = float(np.sum(wp * yp)) if n_pt > 0 else 0.0
        b0 = math.log((pos + 1.0) / (max(0.0, wp_sum - pos) + 1.0)) if n_pt > 0 else 0.0
        params0 = np.zeros(d + 1, dtype=np.float64)
        params0[-1] = b0

        def obj(params: Any) -> tuple[float, Any]:
            w = params[:-1]
            b = params[-1]
            loss = 0.5 * l2 * float(np.dot(w, w))
            grad_w = l2 * w
            grad_b = 0.0

            if n_pt > 0:
                zp = (Xp @ w) + b
                pp = 1.0 / (1.0 + np.exp(-np.clip(zp, -40.0, 40.0)))
                loss += float(np.sum(wp * (np.logaddexp(0.0, zp) - yp * zp)) / wp_sum)
                err_p = wp * (pp - yp) / wp_sum
                grad_w = grad_w + (Xp.T @ err_p)
                grad_b = float(np.sum(err_p))

            if n_pr > 0:
                zd = Xd @ w  # intercept cancels in BT difference!
                pd = 1.0 / (1.0 + np.exp(-np.clip(zd, -40.0, 40.0)))
                # y = 1 for winner - loser
                loss += pairwise_weight * float(np.sum(wpr * np.logaddexp(0.0, -zd)) / wpr_sum)
                err_d = pairwise_weight * wpr * (pd - 1.0) / wpr_sum
                grad_w = grad_w + (Xd.T @ err_d)

            grad = np.empty(d + 1, dtype=np.float64)
            grad[:-1] = grad_w
            grad[-1] = grad_b
            return loss, grad

        res = minimize(obj, params0, method="L-BFGS-B", jac=True, options={"maxiter": 250})
        return res.x[:-1].copy(), float(res.x[-1])

    # Pure-Python fallback
    d = len(X_pt[0]) if n_pt > 0 else len(X_pair_diff[0])
    w_vec = [0.0] * d
    wp_sum = float(sum(w_pt)) or 1.0
    wpr_sum = float(sum(pair_weights)) or 1.0
    pos = sum(wi * yi for wi, yi in zip(w_pt, y_pt))
    b = math.log((pos + 1.0) / (max(0.0, wp_sum - pos) + 1.0)) if n_pt > 0 else 0.0
    lr = 0.25
    for _ in range(150):
        gw = [l2 * wk for wk in w_vec]
        gb = 0.0
        for row, yi, wi in zip(X_pt, y_pt, w_pt):
            z = b + sum(wk * xv for wk, xv in zip(w_vec, row))
            err = wi * (_sigmoid_scalar(z) - yi) / wp_sum
            for j, xv in enumerate(row):
                gw[j] += err * xv
            gb += err
        for row, wi in zip(X_pair_diff, pair_weights):
            z = sum(wk * xv for wk, xv in zip(w_vec, row))
            err = pairwise_weight * wi * (_sigmoid_scalar(z) - 1.0) / wpr_sum
            for j, xv in enumerate(row):
                gw[j] += err * xv
        for j in range(d):
            w_vec[j] -= lr * gw[j]
        b -= lr * gb
    return w_vec, b


def _fit_platt_scaling(logits: Sequence[float], labels: Sequence[float]) -> tuple[float, float]:
    """Fit constrained Platt calibration ``a * logit + b`` with ``a >= 0.05``."""
    n = len(labels)
    if n < 12 or sum(labels) <= 1.0 or sum(labels) >= n - 1.0:
        return 1.0, 0.0

    if _HAS_NUMPY and _HAS_SCIPY and minimize is not None:
        z_arr = np.asarray(logits, dtype=np.float64)
        y_arr = np.asarray(labels, dtype=np.float64)

        def obj(params: Any) -> tuple[float, Any]:
            a, b = params[0], params[1]
            s = a * z_arr + b
            p = 1.0 / (1.0 + np.exp(-np.clip(s, -40.0, 40.0)))
            # Tiny L2 anchor toward (a=1, b=0) to avoid overfitting on small N
            reg = 0.02 * ((a - 1.0) ** 2 + b * b)
            loss = float(np.mean(np.logaddexp(0.0, s) - y_arr * s) + reg)
            err = (p - y_arr) / n
            ga = float(np.sum(err * z_arr) + 0.04 * (a - 1.0))
            gb = float(np.sum(err) + 0.04 * b)
            return loss, np.array([ga, gb], dtype=np.float64)

        res = minimize(
            obj,
            np.array([1.0, 0.0], dtype=np.float64),
            method="L-BFGS-B",
            jac=True,
            bounds=[(0.05, 5.0), (-5.0, 5.0)],
        )
        return float(res.x[0]), float(res.x[1])

    a, b = 1.0, 0.0
    for _ in range(80):
        ga, gb = 0.04 * (a - 1.0), 0.04 * b
        for z, y in zip(logits, labels):
            p = _sigmoid_scalar(a * z + b)
            err = (p - y) / n
            ga += err * z
            gb += err
        a = max(0.05, min(5.0, a - 0.3 * ga))
        b = max(-5.0, min(5.0, b - 0.3 * gb))
    return a, b


def _identity_tokens(item: MarketItem) -> Iterable[tuple[str, str]]:
    for field in ("atom_id", "story_cluster_id", "split_component_id", "twin_equivalence_id",
                  "entailment_group_id", "parent_group_id", "item_key"):
        value = getattr(item, field)
        if value:
            yield field, str(value)
    for name in sorted(
        subject_keys(item.alias_subject_id)
        | subject_keys(item.primary_entity)
        | subject_keys(item.secondary_entity)
    ):
        if name != "unknown":
            yield "alias_subject_id", name
    if item.source and item.external_id:
        yield "market", json.dumps([item.source, item.external_id])
    if item.normalized_title():
        yield "title", item.normalized_title()


def _make_group_folds(items: Sequence[MarketItem], n_folds: int = 5) -> list[int]:
    """Split connected identities, including transitive aliases. Never split a singleton."""
    if n_folds < 1:
        raise ValueError("Positive fold count required")
    parent = list(range(len(items)))
    seen = {}

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, item in enumerate(items):
        for token in _identity_tokens(item):
            parent[root(i)] = root(seen.setdefault(token, i))
    groups = defaultdict(list)
    for i in range(len(items)):
        groups[root(i)].append(i)
    sizes = [0] * n_folds
    result = [0] * len(items)
    for group in sorted(groups.values(), key=lambda g: (-len(g), _sha256_hex(min(items[i].atom_id for i in g)))):
        f = min(range(n_folds), key=sizes.__getitem__)
        sizes[f] += len(group)
        for i in group:
            result[i] = f
    return result


def _check_training(items, pairs):
    for item in [*items, *(it for p in pairs for it in (p.winner, p.loser))]:
        if item.is_sealed_eval or item.surface == "label_claim":
            raise ValueError("Invalid training item (sealed or claim)")


def _playable_labels(items):
    # Reuse the same feature extractor for a separate playable-vs-dull
    # probe. A fix or drop is not an observation of this binary target.
    return [
        replace(it, canonical_grade="great" if it.ordinal_target > 0 else "dull")
        for it in items if it.ordinal_target in (0, 1, 2)
    ]


def _cross_fit_b2(items, pairs, *, playable=False):
    # Include comparison-only endpoints in the identity graph. A preference
    # is usable iff both of its endpoints are outside the validation fold.
    all_items = [*items, *(it for p in pairs for it in (p.winner, p.loser))]
    folds = _make_group_folds(all_items)
    fold = {it.atom_id: f for it, f in zip(all_items, folds)}
    result = {}
    for held in sorted(set(folds)):
        train = [it for it in items if fold[it.atom_id] != held]
        preferences = [p for p in pairs
                       if held not in (fold[p.winner.atom_id], fold[p.loser.atom_id])]
        model = B2_FunRank_Hashed().fit(
            _playable_labels(train) if playable else train,
            [] if playable else preferences,
        )
        for it in all_items:
            if fold[it.atom_id] == held and it.atom_id not in result:
                result[it.atom_id] = model.decision_function(it)
    return result


def _valid_number(x, ceiling):
    return type(x) in (int, float) and math.isfinite(x) and 0 <= x <= ceiling


def complete_cached_traits(item: MarketItem) -> bool:
    values = _parse_json_dict(item.cached_8_traits_json)
    return all(_valid_number(values.get(k), 1) for k in FUN_RANK_FIELDS)


def _tier_fields(item):
    from .gemini_adapter import ORDINAL_0_4_FIELDS, SLOT_MODEL
    from .semantics import _VERSION

    extra = _parse_json_dict(item.extra_json)
    fields = extra.get("tier1_admitted_fields")
    if (
        item.model_version != _VERSION + ":" + SLOT_MODEL
        or extra.get("tier1_slot_model") != SLOT_MODEL
        or type(extra.get("tier1_slots_abstained")) is not bool
        or not isinstance(fields, list)
        or not all(isinstance(f, str) for f in fields)
        or len(fields) != len(set(fields))
        or not set(fields) <= {*ORDINAL_0_4_FIELDS, "unaided_prior_pct"}
    ):
        return ()
    return tuple(sorted(fields))


def _tier_column(field):
    if field == "unaided_prior_pct":
        return "unaided_prior_p"
    key = field.removesuffix("_0_4")
    return key if key == "is_arbitrary_line" else key + "_score"


def complete_tier1(items: Sequence[MarketItem]) -> bool:
    if not items or not items[0].model_version.startswith("tier1:"):
        return False
    fields = _tier_fields(items[0])
    dim = len(items[0].embedding_f32 or b"")
    allowed = {*UNIFORM_PSYCH_FIELDS, *PARTIAL_CACHED_TRAIT_FIELDS, "unaided_prior_p"}
    if not fields or dim != 768 * 4 or any(_tier_column(f) not in allowed for f in fields):
        return False
    for item in items:
        if item.model_version != items[0].model_version or _tier_fields(item) != fields:
            return False
        vec = _unpack_f32(item.embedding_f32)
        if not vec or len(vec) * 4 != dim or not any(vec) or not all(map(math.isfinite, vec)):
            return False
        for field in fields:
            col = _tier_column(field)
            if not _valid_number(getattr(item, col), 1 if col == "unaided_prior_p" else 4):
                return False
    return True


def _category_prior(item: MarketItem) -> float:
    text = f"{item.llm_sport_category or ''} {item.category or ''}".lower()
    for key, val in _CATEGORY_BASE_RATE_PRIOR.items():
        if key in text:
            return val
    return 0.33


def extract_low_prior_flags(item: MarketItem) -> dict[str, float]:
    """Combine source taxonomy and rubric-independent soft model features."""
    from .topic_priors import flags

    hay = f"{item.canonical_proposition} {item.raw_title} {item.category or ''} {item.llm_sport_category or ''}"
    prior = flags(item)
    for name, pat in LOW_PRIOR_PATTERNS:
        prior[name] = max(prior.get(name, 0.0), float(bool(pat.search(hay))))
    return prior


def _row_slice(mat: Any, idxs: Sequence[int]) -> Any:
    if _HAS_NUMPY and hasattr(mat, "shape"):
        return mat[idxs]
    return [mat[i] for i in idxs]


class E1_SingleStack(BaseRanker):
    """Primary single-market ranking stack: OOF semantics + Two-Head + BT + Platt.

    Parameters
    ----------
    mode : {"two_head_bt", "single_binary"}
        ``two_head_bt`` (default) trains coupled ``P_playable`` and
        ``P_great_given_playable`` (jointly with Bradley-Terry pairwise loss).
        ``single_binary`` collapses ``keep`` and ``dull`` into class 0 for ablation.
    use_pairwise : bool
        Include pairwise preference pairs in Head 1B Bradley-Terry loss.
    l2_sem : float
        L2 regularization for high-dimensional semantic logistic probes.
    l2_head : float
        L2 regularization for tabular/domain coupled heads.
    pairwise_weight : float
        Weight on mean Bradley-Terry pairwise logistic loss (default 0.7).
    """

    def __init__(
        self,
        *,
        mode: str = "two_head_bt",
        use_pairwise: bool = True,
        use_cached_traits: bool = False,
        use_b2_stack: bool = True,
        use_b2_oof_stack: bool | None = None,
        use_tier1: bool = False,
        calibrate: bool = True,
        l2_sem: float = 0.8,
        l2_head: float = 1.5,
        pairwise_weight: float = 0.7,
        svd_components: int = 48,
        keep_svd_dims: int = 16,
    ) -> None:
        if mode not in {"two_head_bt", "single_binary"}:
            raise ValueError(f"Unknown E1_SingleStack mode: {mode}")
        self.mode = mode
        self.use_pairwise = use_pairwise
        self.use_cached_traits = use_cached_traits
        self.use_b2_stack = use_b2_stack if use_b2_oof_stack is None else use_b2_oof_stack
        self.use_b2_oof_stack = self.use_b2_stack
        self.use_tier1 = use_tier1
        self.calibrate = calibrate
        self._tier_fields = ()
        self._tier_version = ""
        self._b2_model = B2_FunRank_Hashed() if self.use_b2_stack else None
        self._b2_playable = B2_FunRank_Hashed() if self.use_b2_stack else None
        self._b2_oof: dict[str, float] = {}
        self.l2_sem = l2_sem
        self.l2_head = l2_head
        self.pairwise_weight = pairwise_weight
        self.svd_components = svd_components
        self.keep_svd_dims = keep_svd_dims
        self.model_id = (
            "E1_SingleStack" if mode == "two_head_bt" else "E1_SingleBinary_Ablation"
        )

        # Learned semantic state
        self._use_dense_embeddings: bool = False
        self._dense_dim: int = 0
        self._tfidf = _TfidfSvdEncoder(n_components=svd_components)
        self._sem_playable_w: Any = None
        self._sem_playable_b: float = 0.0
        self._sem_great_w: Any = None
        self._sem_great_b: float = 0.0
        self._emb_svd_vt: Any = None

        # Learned scaler + head weights + Platt parameters
        self.feature_names: list[str] = []
        self._means: list[float] = []
        self._stds: list[float] = []
        self._head_play_w: Any = None
        self._head_play_b: float = 0.0
        self._head_great_w: Any = None
        self._head_great_b: float = 0.0
        self._platt_play: tuple[float, float] = (1.0, 0.0)
        self._platt_great: tuple[float, float] = (1.0, 0.0)
        self._discover_max: float = 100.0
        self._train_emb_cache: dict[str, tuple[float, float, list[float]]] = {}

    def _fit_semantic_representation(
        self, train_items: Sequence[MarketItem], folds: Sequence[int]
    ) -> tuple[list[float], list[float], list[list[float]]]:
        """Compute leak-free OOF ``sem_playable``, ``sem_great`` log-odds + top-16 dims."""
        n = len(train_items)
        if n == 0:
            return [], [], []

        # Decide whether dense embeddings (e.g. 768-d gemini-embedding-001) are populated
        unpacked = [_unpack_f32(it.embedding_f32) for it in train_items] if self.use_tier1 else []
        populated = [v for v in unpacked if v is not None]
        if self.use_tier1:
            dim = len(populated[0])
            if all(len(v) == dim for v in populated):
                self._use_dense_embeddings = True
                self._dense_dim = dim
                X_sem = np.zeros((n, dim), dtype=np.float64)
                for i, v in enumerate(unpacked):
                    if v is not None:
                        arr = np.asarray(v, dtype=np.float64)
                        norm = float(np.linalg.norm(arr))
                        X_sem[i] = arr / norm if norm > 0 else arr
                # Project top-16 dims via SVD if enough samples
                k = min(self.keep_svd_dims, n - 1, dim - 1)
                if k >= 2 and _HAS_SCIPY and svds is not None:
                    try:
                        _, s, vt = svds(X_sem, k=k, random_state=0)
                        order = np.argsort(-s)
                        self._emb_svd_vt = vt[order].astype(np.float64)
                    except Exception:
                        self._emb_svd_vt = None
                svd_dims = self._project_dense_emb(X_sem)
            else:
                self._use_dense_embeddings = False
                texts = [it.effective_text() for it in train_items]
                X_sem = self._tfidf.fit(texts)
                svd_dims = self._tfidf.project_svd(X_sem, keep_dims=self.keep_svd_dims)
        else:
            self._use_dense_embeddings = False
            texts = [it.effective_text() for it in train_items]
            X_sem = self._tfidf.fit(texts)
            svd_dims = self._tfidf.project_svd(X_sem, keep_dims=self.keep_svd_dims)

        # Build masks for playable (great/keep vs dull) and great (great vs keep or all)
        play_idx = [i for i, it in enumerate(train_items) if it.ordinal_target in (0, 1, 2)]
        play_y = [1.0 if (train_items[i].ordinal_target or 0) >= 1 else 0.0 for i in play_idx]
        play_sw = [train_items[i].sample_weight for i in play_idx]

        if self.mode == "two_head_bt":
            grt_idx = [i for i, it in enumerate(train_items) if it.ordinal_target in (1, 2)]
            grt_y = [1.0 if train_items[i].ordinal_target == 2 else 0.0 for i in grt_idx]
        else:
            grt_idx = [i for i, it in enumerate(train_items) if it.ordinal_target is not None or it.canonical_grade]
            grt_y = [
                1.0 if (train_items[i].canonical_grade == "great" or train_items[i].ordinal_target == 2) else 0.0
                for i in grt_idx
            ]
        grt_sw = [train_items[i].sample_weight for i in grt_idx]

        n_folds = max(folds) + 1 if folds else 1

        oof_play = [0.0] * n
        oof_great = [0.0] * n
        l2_sem_eff = self.l2_sem if not self._use_dense_embeddings else max(self.l2_sem, 2.0)

        if n_folds >= 2:
            for f in range(n_folds):
                val_idxs = [i for i in range(n) if folds[i] == f]
                if not val_idxs:
                    continue
                if self._use_dense_embeddings:
                    X_probe = X_sem
                else:
                    # Even the probe vocabulary and IDF exclude the inner validation set.
                    enc = _TfidfSvdEncoder(n_components=0)
                    enc.fit([t for i, t in enumerate(texts) if folds[i] != f])
                    X_probe = enc.transform(texts)
                X_val = _row_slice(X_probe, val_idxs)

                tr_p = [i for i in play_idx if folds[i] != f]
                if len(tr_p) >= 6:
                    yp = [1.0 if (train_items[i].ordinal_target or 0) >= 1 else 0.0 for i in tr_p]
                    swp = [train_items[i].sample_weight for i in tr_p]
                    if 0.0 < sum(yp) < len(yp):
                        wp, bp = _fit_logistic_sparse_or_dense(_row_slice(X_probe, tr_p), yp, l2=l2_sem_eff, sample_weights=swp)
                        for idx, z in zip(val_idxs, _predict_logit(X_val, wp, bp)):
                            oof_play[idx] = z

                tr_g = [i for i in grt_idx if folds[i] != f]
                if len(tr_g) >= 6:
                    if self.mode == "two_head_bt":
                        yg = [1.0 if train_items[i].ordinal_target == 2 else 0.0 for i in tr_g]
                    else:
                        yg = [
                            1.0 if (train_items[i].canonical_grade == "great" or train_items[i].ordinal_target == 2) else 0.0
                            for i in tr_g
                        ]
                    swg = [train_items[i].sample_weight for i in tr_g]
                    if 0.0 < sum(yg) < len(yg):
                        wg, bg = _fit_logistic_sparse_or_dense(_row_slice(X_probe, tr_g), yg, l2=l2_sem_eff, sample_weights=swg)
                        for idx, z in zip(val_idxs, _predict_logit(X_val, wg, bg)):
                            oof_great[idx] = z

        # Fit full semantic probes for inference on unseen items
        if len(play_idx) >= 4 and 0.0 < sum(play_y) < len(play_y):
            self._sem_playable_w, self._sem_playable_b = _fit_logistic_sparse_or_dense(
                _row_slice(X_sem, play_idx), play_y, l2=l2_sem_eff, sample_weights=play_sw
            )
        else:
            self._sem_playable_w, self._sem_playable_b = None, 0.0

        if len(grt_idx) >= 4 and 0.0 < sum(grt_y) < len(grt_y):
            self._sem_great_w, self._sem_great_b = _fit_logistic_sparse_or_dense(
                _row_slice(X_sem, grt_idx), grt_y, l2=l2_sem_eff, sample_weights=grt_sw
            )
        else:
            self._sem_great_w, self._sem_great_b = None, 0.0

        return oof_play, oof_great, svd_dims

    def _project_dense_emb(self, X_emb: Any) -> list[list[float]]:
        n_docs = X_emb.shape[0]
        if self._emb_svd_vt is None or not _HAS_NUMPY:
            return [[0.0] * self.keep_svd_dims for _ in range(n_docs)]
        proj = X_emb @ self._emb_svd_vt.T
        k = proj.shape[1]
        out: list[list[float]] = []
        for i in range(n_docs):
            row = [float(proj[i, j]) for j in range(min(k, self.keep_svd_dims))]
            if len(row) < self.keep_svd_dims:
                row.extend([0.0] * (self.keep_svd_dims - len(row)))
            out.append(row)
        return out

    def _transform_semantic(
        self, items: Sequence[MarketItem]
    ) -> tuple[list[float], list[float], list[list[float]]]:
        n = len(items)
        if n == 0:
            return [], [], []
        if self._use_dense_embeddings and _HAS_NUMPY:
            X_sem = np.zeros((n, self._dense_dim), dtype=np.float64)
            for i, it in enumerate(items):
                v = _unpack_f32(it.embedding_f32)
                if v is not None and len(v) == self._dense_dim:
                    arr = np.asarray(v, dtype=np.float64)
                    norm = float(np.linalg.norm(arr))
                    X_sem[i] = arr / norm if norm > 0 else arr
            svd_dims = self._project_dense_emb(X_sem)
        else:
            texts = [it.effective_text() for it in items]
            X_sem = self._tfidf.transform(texts)
            svd_dims = self._tfidf.project_svd(X_sem, keep_dims=self.keep_svd_dims)

        if self._sem_playable_w is not None:
            sp = _predict_logit(X_sem, self._sem_playable_w, self._sem_playable_b)
        else:
            sp = [0.0] * n
        if self._sem_great_w is not None:
            sg = _predict_logit(X_sem, self._sem_great_w, self._sem_great_b)
        else:
            sg = [0.0] * n
        return sp, sg, svd_dims

    def _build_feature_row(
        self,
        item: MarketItem,
        sem_play: float,
        sem_great: float,
        svd_dims: Sequence[float],
        b2_logit: float = 0.0,
        b2_playable: float = 0.0,
    ) -> list[float]:
        names: list[str] = []
        vals: list[float] = []

        def add(name: str, val: float) -> None:
            names.append(name)
            vals.append(float(val) if math.isfinite(val) else 0.0)

        # 1. Semantic OOF features + top SVD/embedding dims
        add("oof_sem_playable", sem_play)
        add("oof_sem_great", sem_great)
        if self.use_b2_stack:
            add("oof_b2_great_logit", b2_logit)
            add("oof_b2_playable_logit", b2_playable)
        for j in range(self.keep_svd_dims):
            add(f"sem_dim_{j}", svd_dims[j] if j < len(svd_dims) else 0.0)

        # 2. Probability geometry
        p_raw = item.p_market
        missing_price = 1.0 if (p_raw is None or not (0.0 <= p_raw <= 1.0)) else 0.0
        p = 0.5 if missing_price else max(0.001, min(0.999, float(p_raw)))
        cached = _parse_json_dict(item.cached_8_traits_json) if self.use_cached_traits else {}
        traits = {f.removesuffix("_0_4"): getattr(item, _tier_column(f)) / 4
                  for f in self._tier_fields if f != "unaided_prior_pct"}
        fam_norm = traits.get("familiarity", cached.get("familiarity", 0.5))
        is_tail = 1.0 if (not missing_price and p < 0.08) else 0.0
        fam_proxy_high = (
            1.0
            if (fam_norm >= 0.65 or (item.event_linked == 1) or ((item.volume_24h or 0.0) >= 5000.0))
            else 0.0
        )
        add("p_market", p)
        add("missing_price_flag", missing_price)
        add("binary_entropy", _binary_entropy(p))
        add("abs_p_minus_half", abs(p - 0.5))
        add("is_tail_longshot", is_tail)
        add("is_iconic_longshot", 1.0 if (is_tail > 0.5 and fam_proxy_high > 0.5) else 0.0)

        # 3. Intuition gap
        prior = item.unaided_prior_p if "unaided_prior_pct" in self._tier_fields else _category_prior(item)
        surprise_gap = abs(p - prior)
        add("unaided_prior_p", prior)
        add("surprise_gap", surprise_gap)
        add("kl_surprise", _binary_kl(p, prior))

        # 4. Feature availability is a model choice, never a row-level feature.
        for field in sorted(traits):
            add("tier1_" + field, traits[field])
        if self.use_cached_traits:
            for field in FUN_RANK_FIELDS:
                add("cached_" + field, cached[field])
        if traits or cached:
            add("ix_surprise_gap_x_familiarity", surprise_gap * fam_norm)

        md = (item.macro_domain or "").strip().lower() if self.use_tier1 else ""
        for dom_name in _MACRO_DOMAINS:
            add(f"dom_{dom_name}", 1.0 if md == dom_name else 0.0)
        pred_f = (item.predicate_family or "").strip().lower() if self.use_tier1 else ""
        add("is_founder_12_predicate", 1.0 if pred_f in _FOUNDER_12_PREDICATES else 0.0)
        add("is_sports_general_pred", 1.0 if pred_f == "sports_general" else 0.0)

        # 5. Market structure & dynamics
        vol24 = max(0.0, float(item.volume_24h or 0.0))
        add("log1p_volume_24h", math.log1p(vol24))
        add("zero_vol24h_sleeper", float(item.volume_24h == 0.0))
        is_field = 1.0 if (item.atom_kind in ("field_market", "field_outcome_leg") or item.outcome_count > 2) else 0.0
        add("is_field_market", is_field)
        add("field_top2_closeness", float(item.field_top2_closeness or 0.0))
        add("field_entropy", float(item.field_entropy or 0.0))
        add("is_short_non_will", float(item.is_short_non_will))
        dtr = max(0.0, float(item.days_to_resolution or 0.0))
        add("log1p_days_to_resolution", math.log1p(dtr))
        disc_raw = max(0.0, float(item.discover_incumbent_score or 0.0))
        add("discover_incumbent_score", min(2.0, disc_raw / max(self._discover_max, 1.0)))
        qcls = (item.discover_quality_class or "").strip().lower()
        add("discover_quality_is_normal", 1.0 if qcls == "normal" else 0.0)
        add("discover_quality_is_low", 1.0 if qcls in {"low", "weak", "demoted", "poor"} else 0.0)
        title = item.canonical_proposition or item.raw_title
        add("title_word_count", float(len(title.split())))
        add("has_proper_noun", 1.0 if _PROPER_NOUN_RE.search(title) else 0.0)
        add("has_year_202x", 1.0 if _YEAR_202X_RE.search(title) else 0.0)
        add("has_numeric_dollar_or_pct", 1.0 if _NUM_DOLLAR_PCT_RE.search(title) else 0.0)

        # 6. Founder Low-Prior Standalone Category Flags (soft regularized features)
        lp_flags = extract_low_prior_flags(item)
        for fname, fval in lp_flags.items():
            add(f"lp_{fname}", fval)

        if not self.feature_names:
            self.feature_names = names
        return vals

    def _fit_scaler(self, rows: list[list[float]]) -> None:
        if not rows:
            return
        d = len(rows[0])
        n = len(rows)
        means = [0.0] * d
        stds = [1.0] * d
        for j in range(d):
            m = sum(r[j] for r in rows) / n
            var = sum((r[j] - m) ** 2 for r in rows) / n
            means[j] = m
            stds[j] = math.sqrt(var) if var > 1e-10 else 1.0
        self._means = means
        self._stds = stds

    def _scale_matrix(self, rows: list[list[float]]) -> Any:
        scaled: list[list[float]] = []
        for r in rows:
            scaled.append(
                [max(-6.0, min(6.0, (x - m) / s)) for x, m, s in zip(r, self._means, self._stds)]
            )
        if _HAS_NUMPY:
            return np.asarray(scaled, dtype=np.float64)
        return scaled

    def _validate_features(self, items, *, fitting=False):
        if self.use_cached_traits and not all(map(complete_cached_traits, items)):
            raise ValueError("Incomplete cached traits: require all eight continuous fields")
        if self.use_tier1:
            if not _HAS_NUMPY or not complete_tier1(items):
                raise ValueError("Incomplete Tier 1 features or missing NumPy")
            fields = _tier_fields(items[0])
            version = items[0].model_version
            if fitting:
                self._tier_fields, self._tier_version = fields, version
            elif (fields != self._tier_fields or version != self._tier_version
                  or len(items[0].embedding_f32) != self._dense_dim * 4):
                raise ValueError("Tier 1 feature schema changed between training and prediction")

    def _calibration(self, items, pairs, fold):
        # Fitting Platt on a second split of the *same* level-one scores leaks
        # a held label into other rows. Refit the entire pipeline inside each split.
        play_logits, play_y, great_logits, great_y = [], [], [], []
        for f in sorted({fold[it.atom_id] for it in items}):
            train = [it for it in items if fold[it.atom_id] != f]
            valid = [it for it in items if fold[it.atom_id] == f]
            if len(train) < 6:
                continue
            inner = E1_SingleStack(
                mode=self.mode, use_pairwise=self.use_pairwise,
                use_cached_traits=self.use_cached_traits, use_b2_stack=self.use_b2_stack,
                use_tier1=self.use_tier1, l2_sem=self.l2_sem, l2_head=self.l2_head,
                pairwise_weight=self.pairwise_weight, svd_components=self.svd_components,
                keep_svd_dims=self.keep_svd_dims, calibrate=False,
            ).fit(train, [p for p in pairs if f not in (fold[p.winner.atom_id], fold[p.loser.atom_id])])
            for it, score in zip(valid, inner.predict(valid)):
                if it.ordinal_target in (0, 1, 2) and inner._head_play_w is not None:
                    play_logits.append(score.raw_logit_playable)
                    play_y.append(float(it.ordinal_target >= 1))
                if (it.ordinal_target in (1, 2) or self.mode == "single_binary") and inner._head_great_w is not None:
                    great_logits.append(score.raw_logit_great_cond)
                    great_y.append(float(it.canonical_grade == "great"))
        self._platt_play = _fit_platt_scaling(play_logits, play_y)
        self._platt_great = _fit_platt_scaling(great_logits, great_y)

    def fit(
        self,
        train_items: Sequence[MarketItem],
        pairwise_pairs: Sequence[PairwisePair] | None = None,
    ) -> "E1_SingleStack":
        if not train_items:
            raise ValueError("No training items")
        pairwise_pairs = list(pairwise_pairs or ()) if self.use_pairwise and self.mode == "two_head_bt" else []
        _check_training(train_items, pairwise_pairs)
        all_rows = [*train_items, *(ep for pair in pairwise_pairs for ep in (pair.winner, pair.loser))]
        self._validate_features(all_rows, fitting=True)
        fold = {it.atom_id: f for it, f in zip(all_rows, _make_group_folds(all_rows))}
        if self.use_b2_stack:
            self._b2_oof = _cross_fit_b2(train_items, pairwise_pairs)
            play_oof = _cross_fit_b2(train_items, pairwise_pairs, playable=True)
            self._b2_model.fit(train_items, pairwise_pairs)
            self._b2_playable.fit(_playable_labels(train_items), [])
        self._tfidf = _TfidfSvdEncoder(n_components=self.svd_components)
        self._emb_svd_vt = None
        self._discover_max = 100.0
        self._platt_play = self._platt_great = (1.0, 0.0)
        self.feature_names = []
        disc_vals = [
            float(it.discover_incumbent_score)
            for it in train_items
            if it.discover_incumbent_score is not None and it.discover_incumbent_score > 0
        ]
        if disc_vals:
            disc_vals.sort()
            self._discover_max = max(1.0, disc_vals[int(0.95 * (len(disc_vals) - 1))])

        # Pair-only items need cross-fitted semantic probes too. Never use a
        # comparison endpoint's incidental ordinal metadata as a training label.
        probe_rows = list(train_items)
        by_atom = {it.atom_id: i for i, it in enumerate(train_items)}
        for pair in pairwise_pairs:
            for ep in (pair.winner, pair.loser):
                if ep.atom_id not in by_atom:
                    by_atom[ep.atom_id] = len(probe_rows)
                    probe_rows.append(replace(ep, canonical_grade=None, ordinal_target=None))
        oof_play, oof_great, svd_dims = self._fit_semantic_representation(
            probe_rows, [fold[it.atom_id] for it in probe_rows]
        )
        raw_rows = [
            self._build_feature_row(
                it, oof_play[i], oof_great[i], svd_dims[i],
                self._b2_oof[it.atom_id] if self.use_b2_stack else 0.0,
                play_oof[it.atom_id] if self.use_b2_stack else 0.0,
            )
            for i, it in enumerate(probe_rows)
        ]
        self._fit_scaler(raw_rows[:len(train_items)])
        X_all = self._scale_matrix(raw_rows)
        X_pair_diff: Any = []
        pair_weights: list[float] = []
        if pairwise_pairs:
            diff_rows: list[list[float]] = []
            for pair in pairwise_pairs:
                w_id, l_id = pair.winner.atom_id, pair.loser.atom_id
                if w_id == l_id:
                    continue
                vw = X_all[by_atom[w_id]]
                vl = X_all[by_atom[l_id]]
                diff_rows.append([float(a - b) for a, b in zip(vw, vl)])
                pair_weights.append(float(pair.weight))
            if diff_rows:
                X_pair_diff = np.asarray(diff_rows, dtype=np.float64) if _HAS_NUMPY else diff_rows

        # ---- Head 1A: P_playable (great/keep=1 vs dull=0; mask fix/drop) ----
        play_idx = [i for i, it in enumerate(train_items) if it.ordinal_target in (0, 1, 2)]
        play_y = [1.0 if (train_items[i].ordinal_target or 0) >= 1 else 0.0 for i in play_idx]
        play_sw = [train_items[i].sample_weight for i in play_idx]

        if self.mode == "two_head_bt" and len(play_idx) >= 4 and 0.0 < sum(play_y) < len(play_y):
            self._head_play_w, self._head_play_b = _fit_logistic_sparse_or_dense(
                _row_slice(X_all, play_idx), play_y, l2=self.l2_head, sample_weights=play_sw
            )
        else:
            self._head_play_w, self._head_play_b = None, 0.0
            self._platt_play = (1.0, 0.0)

        # ---- Head 1B: P_great_given_playable (great=1 vs keep=0 + BT pairs) ----
        if self.mode == "two_head_bt":
            grt_idx = [i for i, it in enumerate(train_items) if it.ordinal_target in (1, 2)]
            grt_y = [1.0 if train_items[i].ordinal_target == 2 else 0.0 for i in grt_idx]
        else:
            grt_idx = [i for i, it in enumerate(train_items) if it.ordinal_target is not None or it.canonical_grade]
            grt_y = [
                1.0 if (train_items[i].canonical_grade == "great" or train_items[i].ordinal_target == 2) else 0.0
                for i in grt_idx
            ]
        grt_sw = [train_items[i].sample_weight for i in grt_idx]

        if len(grt_idx) >= 4 and 0.0 < sum(grt_y) < len(grt_y):
            if self.mode == "two_head_bt" and len(pair_weights) > 0:
                self._head_great_w, self._head_great_b = _fit_joint_bt_logistic(
                    _row_slice(X_all, grt_idx),
                    grt_y,
                    grt_sw,
                    X_pair_diff,
                    pair_weights,
                    l2=self.l2_head,
                    pairwise_weight=self.pairwise_weight,
                )
            else:
                self._head_great_w, self._head_great_b = _fit_logistic_sparse_or_dense(
                    _row_slice(X_all, grt_idx), grt_y, l2=self.l2_head, sample_weights=grt_sw
                )
        else:
            self._head_great_w, self._head_great_b = None, 0.0
            self._platt_great = (1.0, 0.0)
        if self.calibrate:
            self._calibration(train_items, pairwise_pairs, fold)
        return self

    def predict(self, items: Sequence[MarketItem]) -> list[ScoreOutput]:
        if not items:
            return []
        self._validate_features(items)
        sp, sg, svd_dims = self._transform_semantic(items)
        raw_rows = [
            self._build_feature_row(it, sp[i], sg[i], svd_dims[i],
                                    self._b2_model.decision_function(it) if self.use_b2_stack else 0.0,
                                    self._b2_playable.decision_function(it) if self.use_b2_stack else 0.0)
            for i, it in enumerate(items)
        ]
        X = self._scale_matrix(raw_rows)

        if self.mode == "two_head_bt" and self._head_play_w is not None:
            raw_play_logits = _predict_logit(X, self._head_play_w, self._head_play_b)
        else:
            raw_play_logits = [10.0] * len(items)

        if self._head_great_w is not None:
            raw_great_logits = _predict_logit(X, self._head_great_w, self._head_great_b)
        else:
            raw_great_logits = [0.0] * len(items)

        ap, bp = self._platt_play
        ag, bg = self._platt_great

        out: list[ScoreOutput] = []
        for i, it in enumerate(items):
            lp = raw_play_logits[i]
            lg = raw_great_logits[i]
            if self.mode == "two_head_bt":
                p_play = _sigmoid_scalar(ap * lp + bp)
                p_gc = _sigmoid_scalar(ag * lg + bg)
                p_great = p_play * p_gc
                utility = p_play * (0.25 + 0.75 * p_gc)
                if p_great >= 0.35 or (p_play >= 0.55 and p_gc >= 0.55):
                    grade = "great"
                elif p_play < 0.45:
                    grade = "dull"
                else:
                    grade = "keep"
            else:
                p_play = 1.0
                p_gc = _sigmoid_scalar(ag * lg + bg)
                p_great = p_gc
                utility = p_gc
                grade = "great" if p_gc >= 0.40 else ("keep" if p_gc >= 0.18 else "dull")

            out.append(
                ScoreOutput(
                    atom_id=it.atom_id,
                    item_key=it.effective_key(),
                    utility_score=utility,
                    p_playable=p_play,
                    p_great_given_playable=p_gc,
                    p_great=p_great,
                    predicted_grade=grade,
                    blind_spot_score=_compute_blind_spot_score(p_great, it),
                    raw_logit_playable=lp,
                    raw_logit_great_cond=lg,
                    model_id=self.model_id,
                    story_cluster_id=it.story_cluster_id,
                    split_component_id=it.split_component_id,
                    primary_component_id=it.primary_component_id,
                    entailment_group_id=it.entailment_group_id,
                    alias_subject_id=it.alias_subject_id,
                    macro_domain=it.macro_domain,
                    llm_sport_category=it.llm_sport_category,
                    primary_entity=it.primary_entity,
                    predicate_family=it.predicate_family,
                    discover_rank_pct=it.discover_rank_pct,
                    old_1450_eligible=it.old_1450_eligible,
                )
            )
        return out


# ---------------------------------------------------------------------------
# Submodular Top-K Diversity Selector
# ---------------------------------------------------------------------------


def ranking_subjects(items: Sequence[MarketItem | ScoreOutput]) -> dict[str, str]:
    return subject_components(
        (it.atom_id, it.alias_subject_id, it.primary_entity, it.primary_component_id)
        for it in items
    )


def select_diverse_topk(
    scored_items: Sequence[ScoreOutput],
    k: int = 20,
    *,
    max_per_story_cluster: int = 1,
    max_per_alias_subject: int = 1,
    max_per_predicate_family: int = 2,
    domain_soft_cap: int = 4,
    domain_penalty: float = 0.08,
    entity_penalty: float = 0.06,
) -> list[ScoreOutput]:
    """Submodular greedy top-K selector with entailment & alias deduplication.

    1. Quotients by ``entailment_group_id`` first (best representative per ladder/date rung).
    2. Enforces hard cap of ``max_per_story_cluster`` and ``max_per_alias_subject``
       (fixes alias double-counting).
    3. Applies soft penalty when ``macro_domain`` / ``llm_sport_category`` exceeds
       ``domain_soft_cap`` or ``primary_entity`` repeats.
    """
    if not scored_items or k <= 0:
        return []

    # Step 1: Quotient by entailment_group_id (keep highest utility_score)
    best_by_entail: dict[str, ScoreOutput] = {}
    for sc in scored_items:
        eg = sc.entailment_group_id or sc.atom_id
        prev = best_by_entail.get(eg)
        if prev is None or (sc.utility_score, _uniform_hash01(sc.item_key)) > (
            prev.utility_score,
            _uniform_hash01(prev.item_key),
        ):
            best_by_entail[eg] = sc

    pool = sorted(
        best_by_entail.values(),
        key=lambda x: (-x.utility_score, _sha256_hex(x.item_key)),
    )

    selected: list[ScoreOutput] = []
    cluster_counts: Counter[str] = Counter()
    alias_counts: Counter[str] = Counter()
    pred_counts: Counter[str] = Counter()
    domain_counts: Counter[str] = Counter()
    entity_counts: Counter[str] = Counter()
    used_indices: set[int] = set()

    # Descending raw score is an upper bound on the penalized gain. This also
    # allows filling a slate with eligible items beyond a long near-duplicate run.
    working = pool
    subjects = ranking_subjects(scored_items)

    while len(selected) < k and len(used_indices) < len(working):
        best_idx = -1
        best_gain = -1e18
        for idx, sc in enumerate(working):
            if idx in used_indices:
                continue
            cid = sc.story_cluster_id or sc.atom_id
            if cluster_counts[cid] >= max_per_story_cluster:
                continue
            if sc.utility_score <= best_gain:
                break
            subject = subjects.get(sc.atom_id)
            if subject and alias_counts[subject] >= max_per_alias_subject:
                continue
            pf = (sc.predicate_family or "").strip().lower()
            if pf and pf not in ("general", "sports_general") and pred_counts[pf] >= max_per_predicate_family:
                continue
            dom = (sc.macro_domain or sc.llm_sport_category or "").strip().lower()
            ent = (sc.primary_entity or "").strip().lower()
            gain = sc.utility_score
            if dom and domain_counts[dom] >= domain_soft_cap:
                gain -= domain_penalty * (domain_counts[dom] - domain_soft_cap + 1)
            if ent and entity_counts[ent] > 0:
                gain -= entity_penalty * entity_counts[ent]
            if gain > best_gain:
                best_gain = gain
                best_idx = idx
        if best_idx < 0:
            break
        used_indices.add(best_idx)
        chosen = working[best_idx]
        selected.append(chosen)
        cluster_counts[chosen.story_cluster_id or chosen.atom_id] += 1
        if subject := subjects.get(chosen.atom_id):
            alias_counts[subject] += 1
        pf_c = (chosen.predicate_family or "").strip().lower()
        if pf_c and pf_c not in ("general", "sports_general"):
            pred_counts[pf_c] += 1
        dom = (chosen.macro_domain or chosen.llm_sport_category or "").strip().lower()
        if dom:
            domain_counts[dom] += 1
        ent = (chosen.primary_entity or "").strip().lower()
        if ent:
            entity_counts[ent] += 1

    return selected


__all__ = [
    "B0_Random",
    "B1_Discover_Incumbent",
    "B2_FunRank_Hashed",
    "BaseRanker",
    "E1_SingleStack",
    "LOW_PRIOR_PATTERNS",
    "MarketItem",
    "PairwisePair",
    "ScoreOutput",
    "extract_low_prior_flags",
    "fetch_atoms_by_ids",
    "fetch_catalog_atoms",
    "load_training_dataset",
    "normalized_text",
    "populate_discover_rank_pcts",
    "select_diverse_topk",
]

"""Canonical SQLite warehouse schema and shared dataclasses for the research loop."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS catalog_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    exported_at TEXT NOT NULL,
    source_db_sha256 TEXT NOT NULL,
    total_markets INTEGER NOT NULL,
    total_outcomes INTEGER NOT NULL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS market_atoms (
    atom_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES catalog_snapshots(snapshot_id),
    market_id INTEGER,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    parent_group_id TEXT,
    atom_kind TEXT NOT NULL,           -- 'binary_market' | 'field_market' | 'field_outcome_leg'
    raw_title TEXT NOT NULL,
    canonical_proposition TEXT NOT NULL,
    rules_text TEXT,
    category TEXT,
    llm_sport_category TEXT,
    p_market REAL,
    bid_ask_spread REAL,
    lifetime_volume REAL,
    volume_24h REAL,
    open_interest REAL,
    event_linked INTEGER NOT NULL DEFAULT 0,
    source_quotes_json TEXT,          -- display evidence only, never a model feature
    outcome_count INTEGER NOT NULL DEFAULT 0,
    field_top2_closeness REAL,
    field_entropy REAL,
    resolution_date TEXT,
    days_to_resolution REAL,
    is_crypto INTEGER NOT NULL DEFAULT 0,
    is_short_non_will INTEGER NOT NULL DEFAULT 0,
    old_1450_eligible INTEGER NOT NULL DEFAULT 0,
    book_valid INTEGER NOT NULL DEFAULT 0,
    book_invalid_reason TEXT,
    taste_valid INTEGER NOT NULL DEFAULT 0,
    taste_invalid_reason TEXT,
    discover_incumbent_score REAL,
    discover_quality_class TEXT,
    discover_story_key TEXT,
    discover_rank INTEGER,
    twin_equivalence_id TEXT NOT NULL,
    entailment_group_id TEXT NOT NULL,
    story_cluster_id TEXT NOT NULL,
    alias_subject_id TEXT,
    cv_fold INTEGER,                   -- 0..4 for development clusters, NULL for sealed vault
    is_sealed_eval INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS ix_atoms_valid ON market_atoms(book_valid, taste_valid, atom_kind);
CREATE INDEX IF NOT EXISTS ix_atoms_cluster ON market_atoms(story_cluster_id);
CREATE INDEX IF NOT EXISTS ix_atoms_entail ON market_atoms(entailment_group_id);
CREATE INDEX IF NOT EXISTS ix_atoms_twin ON market_atoms(twin_equivalence_id);
CREATE INDEX IF NOT EXISTS ix_atoms_mkt ON market_atoms(source, external_id);

CREATE TABLE IF NOT EXISTS atom_semantics (
    atom_id TEXT PRIMARY KEY REFERENCES market_atoms(atom_id),
    model_version TEXT NOT NULL,
    primary_entity TEXT,
    primary_entity_type TEXT,
    secondary_entity TEXT,
    geo_anchor TEXT,
    geo_state TEXT,
    macro_domain TEXT,
    life_domain TEXT,
    predicate_family TEXT,
    polarity INTEGER NOT NULL DEFAULT 0,
    salient_number REAL,
    salient_unit TEXT,
    horizon_bucket TEXT,
    is_arbitrary_line REAL,
    familiarity_score REAL,
    stakes_score REAL,
    vivid_scene_score REAL,
    turning_point_score REAL,
    opposing_reasons_score REAL,
    rooting_interest_score REAL,
    novelty_score REAL,
    curiosity_score REAL,
    conversation_score REAL,
    intuition_score REAL,
    specificity_score REAL,
    surprise_score REAL,
    unaided_prior_p REAL,
    cached_8_traits_json TEXT,
    embedding_f32 BLOB,
    extra_json TEXT
);

CREATE INDEX IF NOT EXISTS ix_sem_entity ON atom_semantics(primary_entity);
CREATE INDEX IF NOT EXISTS ix_sem_geo ON atom_semantics(geo_anchor);
CREATE INDEX IF NOT EXISTS ix_sem_pred ON atom_semantics(predicate_family);
CREATE INDEX IF NOT EXISTS ix_sem_num ON atom_semantics(salient_unit, salient_number);

CREATE TABLE IF NOT EXISTS unified_judgments (
    judgment_uid TEXT PRIMARY KEY,
    grader_id TEXT NOT NULL,
    is_founder INTEGER NOT NULL,
    graded_at TEXT,
    as_of_snapshot_id TEXT,
    surface TEXT NOT NULL,
    slate_id TEXT NOT NULL,
    population_regime TEXT NOT NULL,
    judgment_type TEXT NOT NULL,       -- 'ordinal_5' | 'pairwise_pref' | 'group_vs_single' | 'claim_truth_excluded'
    target_kind TEXT NOT NULL,         -- 'single_atom' | 'combination' | 'game_card' | 'claim'
    item_key TEXT NOT NULL,
    atom_ids_json TEXT NOT NULL,
    right_atom_ids_json TEXT,
    market_ids_json TEXT,
    shown_text_json TEXT,
    shown_wording_style TEXT,
    raw_grade TEXT NOT NULL,
    canonical_grade TEXT NOT NULL,
    ordinal_target INTEGER,            -- great=2, keep=1, dull=0, fix/drop/other=NULL
    playable_if_fixed INTEGER NOT NULL DEFAULT 0,
    unsuitable INTEGER NOT NULL DEFAULT 0,
    failure_tag TEXT,
    is_repeat_swap INTEGER NOT NULL DEFAULT 0,
    sampling_propensity REAL,
    sample_weight REAL NOT NULL DEFAULT 1.0,
    story_cluster_id TEXT NOT NULL,
    cv_fold INTEGER,
    is_sealed_eval INTEGER NOT NULL DEFAULT 0,
    retrospective_cv_only INTEGER NOT NULL DEFAULT 1,
    source_file TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_judg_regime ON unified_judgments(population_regime, is_founder);
CREATE INDEX IF NOT EXISTS ix_judg_type ON unified_judgments(judgment_type, target_kind);
CREATE INDEX IF NOT EXISTS ix_judg_cluster ON unified_judgments(story_cluster_id);

CREATE TABLE IF NOT EXISTS prospective_predictions (
    prediction_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    frozen_at TEXT NOT NULL,
    manifest_sha256 TEXT NOT NULL,
    target_kind TEXT NOT NULL,         -- 'single_atom' | 'combination'
    target_key TEXT NOT NULL,
    p_playable REAL,
    p_great REAL,
    utility_score REAL NOT NULL,
    predicted_grade TEXT,
    w1_score INTEGER,
    w1_vector_json TEXT,
    rank_in_universe INTEGER NOT NULL,
    acquisition_arm TEXT NOT NULL,
    sampling_propensity REAL NOT NULL,
    generator TEXT
);

CREATE INDEX IF NOT EXISTS ix_pred_batch ON prospective_predictions(batch_id, model_id);
CREATE INDEX IF NOT EXISTS ix_pred_key ON prospective_predictions(target_key);

CREATE TABLE IF NOT EXISTS spend_ledger (
    call_id TEXT PRIMARY KEY,
    day_utc TEXT NOT NULL,
    task TEXT NOT NULL,
    model TEXT NOT NULL,
    reserved_micros INTEGER NOT NULL,
    charged_micros INTEGER NOT NULL,
    status TEXT NOT NULL,              -- 'reserved' | 'settled' | 'failed'
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_metadata (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(obj: Any) -> str:
    return sha256_text(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    )


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def init_warehouse(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


@dataclass(frozen=True)
class AtomRecord:
    atom_id: str
    snapshot_id: str
    market_id: Optional[int]
    source: str
    external_id: str
    parent_group_id: Optional[str]
    atom_kind: str
    raw_title: str
    canonical_proposition: str
    category: Optional[str]
    llm_sport_category: Optional[str]
    p_market: Optional[float]
    volume_24h: Optional[float]
    event_linked: int
    outcome_count: int
    resolution_date: Optional[str]
    days_to_resolution: Optional[float]
    book_valid: int
    taste_valid: int
    discover_incumbent_score: Optional[float]
    discover_quality_class: Optional[str]
    twin_equivalence_id: str
    entailment_group_id: str
    story_cluster_id: str
    alias_subject_id: Optional[str] = None
    cv_fold: Optional[int] = None
    is_sealed_eval: int = 0


@dataclass(frozen=True)
class ComboCandidate:
    combo_id: str
    generator: str
    atom_ids: tuple[str, ...]
    titles: tuple[str, ...]
    probabilities: tuple[float, ...]
    entities: tuple[str, ...]
    life_domains: tuple[str, ...]
    prompt: str
    headline: str
    bridge_reason: str
    context_line: str
    score: float
    synergy_score: float
    familiarity_floor: float
    prob_tension: float
    intuition_inversion: int
    stakes_contrast: float
    ordinary_ingredients: int
    w1_score: int
    w1_vector: dict[str, int]
    w1_predicted_grade: str
    feature_dict: dict[str, float] = field(default_factory=dict)

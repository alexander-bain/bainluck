"""Pure contract and PostgreSQL immutability DDL for ``research_trial_manifests`` (#16355).

Holds zero database, FastAPI, Redis, or network imports so both the Alembic
migration (``alembic/versions/trial_manifests_16355.py``), SQLAlchemy's
``after_create`` hook, the service layer, and unit/CLI verification scripts
share one single source of truth.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

TABLE_NAME = "research_trial_manifests"
SCHEMA_VERSION = "research-trial-manifest/v1"
SUPPORTED_SCHEMA_VERSIONS = frozenset({SCHEMA_VERSION})
BENCHMARK_AUDIT_SCHEMA_VERSION = "research-trial-benchmark-audit/v1"
PROVENANCE_LIVE = "db_stamped_live"
PROVENANCE_HISTORICAL = "historical_backfill"
BENCHMARK_STATUSES: tuple[str, ...] = (
    "blind_verified",
    "pre_seal_contaminated",
    "unverified_missing_first_shown",
    "historical_backfill",
    "pending_unanswered",
)

TRIAL_KEY_PATTERN = r"^[a-z0-9][a-z0-9_.:-]{1,119}$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"

TRIAL_KEY_RE = re.compile(TRIAL_KEY_PATTERN)
BATCH_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.:-]{1,119}$")
SHA256_RE = re.compile(SHA256_PATTERN)

#: Keys that represent sealed pre-offer information or ground truth and must
#: never appear at any nesting depth inside ``public_metadata``.
FORBIDDEN_PUBLIC_METADATA_KEYS = frozenset(
    {
        "answer",
        "answer_key",
        "answers",
        "arm",
        "arms",
        "atom_ids",
        "frozen_score",
        "frozen_scores",
        "generator_family",
        "ground_truth",
        "is_winner",
        "label",
        "labels",
        "model_scores",
        "private_key",
        "sealed",
        "sealed_manifest",
        "sealed_payload",
        "story_cluster_ids",
        "truth",
        "winner",
    }
)

# --- PostgreSQL immutability trigger DDL (PG 14–17 compatible) --------------

ROW_IMMUTABILITY_FN = "reject_research_trial_manifest_mutation"
ROW_IMMUTABILITY_TRIGGER = "trg_research_trial_manifest_immutable"
TRUNCATE_IMMUTABILITY_FN = "reject_research_trial_manifest_truncate"
TRUNCATE_IMMUTABILITY_TRIGGER = "trg_research_trial_manifest_no_truncate"

CREATE_ROW_IMMUTABILITY_FN_SQL = f"""
CREATE OR REPLACE FUNCTION {ROW_IMMUTABILITY_FN}() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION
        '{TABLE_NAME} is write-once and immutable; % is forbidden on trial_key=%',
        TG_OP, OLD.trial_key
        USING ERRCODE = '55000';
END
$$
"""

CREATE_ROW_IMMUTABILITY_TRIGGER_SQL = f"""
CREATE TRIGGER {ROW_IMMUTABILITY_TRIGGER}
BEFORE UPDATE OR DELETE ON {TABLE_NAME}
FOR EACH ROW
EXECUTE FUNCTION {ROW_IMMUTABILITY_FN}()
"""

CREATE_TRUNCATE_IMMUTABILITY_FN_SQL = f"""
CREATE OR REPLACE FUNCTION {TRUNCATE_IMMUTABILITY_FN}() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION
        '{TABLE_NAME} is write-once and immutable; TRUNCATE is forbidden'
        USING ERRCODE = '55000';
END
$$
"""

CREATE_TRUNCATE_IMMUTABILITY_TRIGGER_SQL = f"""
CREATE TRIGGER {TRUNCATE_IMMUTABILITY_TRIGGER}
BEFORE TRUNCATE ON {TABLE_NAME}
FOR EACH STATEMENT
EXECUTE FUNCTION {TRUNCATE_IMMUTABILITY_FN}()
"""

DROP_ROW_IMMUTABILITY_TRIGGER_SQL = (
    f"DROP TRIGGER IF EXISTS {ROW_IMMUTABILITY_TRIGGER} ON {TABLE_NAME}"
)
DROP_ROW_IMMUTABILITY_FN_SQL = f"DROP FUNCTION IF EXISTS {ROW_IMMUTABILITY_FN}()"
DROP_TRUNCATE_IMMUTABILITY_TRIGGER_SQL = (
    f"DROP TRIGGER IF EXISTS {TRUNCATE_IMMUTABILITY_TRIGGER} ON {TABLE_NAME}"
)
DROP_TRUNCATE_IMMUTABILITY_FN_SQL = (
    f"DROP FUNCTION IF EXISTS {TRUNCATE_IMMUTABILITY_FN}()"
)


# --- Domain errors ----------------------------------------------------------


class ManifestError(Exception):
    """Base error for research trial manifest operations."""


class ManifestValidationError(ManifestError):
    """Input failed contract validation (maps to HTTP 422)."""


class ManifestDigestMismatchError(ManifestValidationError):
    """Supplied SHA-256 digest did not match the canonical payload (HTTP 422)."""


class ManifestConflictError(ManifestError):
    """A manifest with the same trial_key already exists with different content (HTTP 409)."""


class ManifestNotFoundError(ManifestError):
    """No manifest exists for the requested trial_key (HTTP 404)."""


class ManifestIntegrityError(ManifestError):
    """Stored manifest failed SHA-256 verification on read (fail-closed HTTP 500)."""


# --- Pure helpers -----------------------------------------------------------


def parse_utc_datetime(value: datetime | str | None) -> datetime | None:
    """Parse a datetime or ISO-8601 string into an aware UTC ``datetime``."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return (
            value.astimezone(timezone.utc)
            if value.tzinfo is not None
            else value.replace(tzinfo=timezone.utc)
        )
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return (
        parsed.astimezone(timezone.utc)
        if parsed.tzinfo is not None
        else parsed.replace(tzinfo=timezone.utc)
    )


def format_utc_iso(value: datetime | str | None) -> str | None:
    dt = parse_utc_datetime(value)
    return dt.isoformat() if dt is not None else None


def canonical_manifest_json(payload: Mapping[str, Any]) -> str:
    """Deterministic JSON encoding that rejects ``NaN`` / ``Infinity``."""
    try:
        return json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ManifestValidationError(
            f"Manifest payload is not canonical JSON: {exc}"
        ) from exc


def validate_sealed_items(
    item_count: int, sealed_payload: Mapping[str, Any]
) -> None:
    """Enforce ``item_count == len(sealed_payload['items'])`` and key alignment.

    Prevents an incomplete forecast submission (e.g. ``item_count=50`` with 49
    items, or a map key that disagrees with its entry's ``item_key``) from
    being permanently sealed with a wrong denominator (#16355).
    """
    items = sealed_payload.get("items")
    if not isinstance(items, Mapping) or not items:
        raise ManifestValidationError(
            "sealed_payload must contain a non-empty 'items' mapping."
        )
    if len(items) != item_count:
        raise ManifestValidationError(
            f"item_count ({item_count}) does not match len(sealed_payload['items']) ({len(items)})."
        )
    for map_key, entry in items.items():
        if not isinstance(entry, Mapping):
            raise ManifestValidationError(
                f"sealed_payload['items'][{map_key!r}] must be a JSON object."
            )
        inner_key = entry.get("item_key")
        if not isinstance(inner_key, str) or inner_key != map_key:
            raise ManifestValidationError(
                f"sealed_payload['items'][{map_key!r}].item_key ({inner_key!r}) "
                f"must match map key {map_key!r}."
            )


def find_forbidden_public_keys(value: Any, _path: str = "$") -> list[str]:
    """Recursively locate any sealed/truth key names inside ``public_metadata``."""
    hits: list[str] = []
    if isinstance(value, Mapping):
        for k, v in value.items():
            key_str = str(k)
            lower = key_str.strip().lower()
            cur_path = f"{_path}.{key_str}"
            if lower in FORBIDDEN_PUBLIC_METADATA_KEYS:
                hits.append(cur_path)
            hits.extend(find_forbidden_public_keys(v, cur_path))
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            hits.extend(find_forbidden_public_keys(item, f"{_path}[{idx}]"))
    return hits


def build_digest_envelope(
    *,
    schema_version: str,
    trial_key: str,
    batch_id: str,
    snapshot_id: str,
    item_count: int,
    is_historical_backfill: bool,
    historical_frozen_at: str | None,
    public_metadata: Mapping[str, Any],
    sealed_payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Canonical dictionary whose SHA-256 commits to every immutable content field.

    For live manifests (``is_historical_backfill=False``), ``frozen_at`` is
    stamped by PostgreSQL ``now()`` at insert time and is excluded from the
    pre-insert digest. For historical backfills, ``historical_frozen_at`` is
    caller-supplied and bound into the digest so provenance cannot drift.
    """
    return {
        "schema_version": schema_version,
        "trial_key": trial_key,
        "batch_id": batch_id,
        "snapshot_id": snapshot_id,
        "item_count": item_count,
        "is_historical_backfill": is_historical_backfill,
        "historical_frozen_at": historical_frozen_at,
        "public_metadata": dict(public_metadata),
        "sealed_payload": dict(sealed_payload),
    }


def compute_manifest_sha256(
    *,
    schema_version: str,
    trial_key: str,
    batch_id: str,
    snapshot_id: str,
    item_count: int,
    is_historical_backfill: bool,
    historical_frozen_at: str | None,
    public_metadata: Mapping[str, Any],
    sealed_payload: Mapping[str, Any],
) -> str:
    """Compute lowercase 64-hex SHA-256 over the canonical manifest envelope."""
    envelope = build_digest_envelope(
        schema_version=schema_version,
        trial_key=trial_key,
        batch_id=batch_id,
        snapshot_id=snapshot_id,
        item_count=item_count,
        is_historical_backfill=is_historical_backfill,
        historical_frozen_at=historical_frozen_at,
        public_metadata=public_metadata,
        sealed_payload=sealed_payload,
    )
    return hashlib.sha256(
        canonical_manifest_json(envelope).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True)
class ValidatedTrialManifest:
    """Validated, canonicalized manifest ready for write-once insertion."""

    trial_key: str
    batch_id: str
    snapshot_id: str
    schema_version: str
    item_count: int
    is_historical_backfill: bool
    historical_frozen_at: datetime | None
    historical_frozen_at_iso: str | None
    public_metadata: dict[str, Any]
    sealed_payload: dict[str, Any]
    manifest_sha256: str
    created_by: str


def validate_trial_manifest_input(
    *,
    trial_key: str,
    batch_id: str,
    snapshot_id: str,
    item_count: int,
    sealed_payload: Mapping[str, Any],
    public_metadata: Mapping[str, Any] | None = None,
    schema_version: str = SCHEMA_VERSION,
    is_historical_backfill: bool = False,
    historical_frozen_at: datetime | str | None = None,
    expected_sha256: str | None = None,
    created_by: str = "system",
) -> ValidatedTrialManifest:
    """Validate and canonicalize a candidate write-once manifest."""
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise ManifestValidationError(f"Unsupported schema_version: {schema_version!r}")
    if not isinstance(trial_key, str) or not TRIAL_KEY_RE.match(trial_key):
        raise ManifestValidationError(
            "trial_key must match ^[a-z0-9][a-z0-9_.:-]{1,119}$."
        )
    if not isinstance(batch_id, str) or not BATCH_ID_RE.match(batch_id):
        raise ManifestValidationError(
            "batch_id must match ^[a-z0-9][a-z0-9_.:-]{1,119}$."
        )
    if not isinstance(snapshot_id, str) or not (1 <= len(snapshot_id.strip()) <= 120):
        raise ManifestValidationError("snapshot_id must be 1..120 non-blank characters.")
    clean_snapshot_id = snapshot_id.strip()

    if type(item_count) is not int or item_count < 1:
        raise ManifestValidationError("item_count must be an integer >= 1.")
    if type(is_historical_backfill) is not bool:
        raise ManifestValidationError("is_historical_backfill must be a boolean.")

    if not isinstance(sealed_payload, Mapping) or not sealed_payload:
        raise ManifestValidationError("sealed_payload must be a non-empty JSON object.")
    pub_raw = {} if public_metadata is None else public_metadata
    if not isinstance(pub_raw, Mapping):
        raise ManifestValidationError("public_metadata must be a JSON object.")

    forbidden_hits = find_forbidden_public_keys(pub_raw)
    if forbidden_hits:
        raise ManifestValidationError(
            f"public_metadata contains forbidden sealed keys: {', '.join(forbidden_hits)}"
        )

    clean_created_by = str(created_by or "system").strip()[:80] or "system"

    hist_dt: datetime | None = None
    hist_iso: str | None = None
    if is_historical_backfill:
        hist_dt = parse_utc_datetime(historical_frozen_at)
        if hist_dt is None:
            raise ManifestValidationError(
                "Historical backfill requires a valid ISO-8601 historical_frozen_at."
            )
        hist_iso = hist_dt.isoformat()
    elif historical_frozen_at is not None:
        raise ManifestValidationError(
            "Live manifests cannot supply historical_frozen_at; Postgres stamps frozen_at."
        )

    # Round-trip through canonical JSON to guarantee JSON-clean dict/list types
    # and reject NaN/Infinity before hashing or DB write.
    pub_clean = json.loads(canonical_manifest_json(pub_raw))
    sealed_clean = json.loads(canonical_manifest_json(sealed_payload))
    validate_sealed_items(item_count, sealed_clean)

    computed = compute_manifest_sha256(
        schema_version=schema_version,
        trial_key=trial_key,
        batch_id=batch_id,
        snapshot_id=clean_snapshot_id,
        item_count=item_count,
        is_historical_backfill=is_historical_backfill,
        historical_frozen_at=hist_iso,
        public_metadata=pub_clean,
        sealed_payload=sealed_clean,
    )

    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or not SHA256_RE.match(expected_sha256):
            raise ManifestDigestMismatchError(
                "manifest_sha256 must be a 64-character lowercase hex SHA-256 digest."
            )
        if expected_sha256 != computed:
            raise ManifestDigestMismatchError(
                "Supplied manifest_sha256 does not match canonical manifest digest."
            )

    return ValidatedTrialManifest(
        trial_key=trial_key,
        batch_id=batch_id,
        snapshot_id=clean_snapshot_id,
        schema_version=schema_version,
        item_count=item_count,
        is_historical_backfill=is_historical_backfill,
        historical_frozen_at=hist_dt,
        historical_frozen_at_iso=hist_iso,
        public_metadata=pub_clean,
        sealed_payload=sealed_clean,
        manifest_sha256=computed,
        created_by=clean_created_by,
    )


def verify_row_digest(row: Mapping[str, Any]) -> bool:
    """Recompute the canonical SHA-256 over a stored manifest row mapping."""
    stored = row.get("manifest_sha256")
    if not isinstance(stored, str) or not SHA256_RE.match(stored):
        return False
    hist_iso = format_utc_iso(row.get("historical_frozen_at"))
    try:
        recomputed = compute_manifest_sha256(
            schema_version=str(row["schema_version"]),
            trial_key=str(row["trial_key"]),
            batch_id=str(row["batch_id"]),
            snapshot_id=str(row["snapshot_id"]),
            item_count=int(row["item_count"]),
            is_historical_backfill=bool(row["is_historical_backfill"]),
            historical_frozen_at=hist_iso,
            public_metadata=row["public_metadata"],
            sealed_payload=row["sealed_payload"],
        )
    except (KeyError, TypeError, ValueError, ManifestValidationError):
        return False
    return recomputed == stored


def provenance_mode_for(is_historical_backfill: bool) -> str:
    """Explicit provenance label separating live DB stamps from historical backfills."""
    return PROVENANCE_HISTORICAL if is_historical_backfill else PROVENANCE_LIVE


def anonymize_grader_id(trial_key: str, raw_grader: str) -> str:
    """Stable anonymized grader token scoped to ``trial_key`` (zero raw PII)."""
    digest = hashlib.sha256(f"{trial_key}:{raw_grader}".encode("utf-8")).hexdigest()
    return f"grader:{digest[:12]}"


def classify_benchmark_item(
    *,
    is_historical_backfill: bool,
    sealed_at: datetime,
    earliest_first_shown_at: datetime | None,
    answered_at: datetime | None,
    untracked_arena_deal: bool = False,
    grader_timeline_verified: bool = True,
) -> str:
    """Deterministically classify one sealed manifest item for blind-credit audits.

    Checks pre-seal exposure BEFORE ``pending_unanswered`` so an unanswered
    Taste Arena offer dealt on or before ``sealed_at`` contaminates the item
    immediately (#16490).
    """
    if is_historical_backfill:
        return "historical_backfill"
    if (earliest_first_shown_at is not None and earliest_first_shown_at <= sealed_at) or (
        answered_at is not None and answered_at <= sealed_at
    ):
        return "pre_seal_contaminated"
    if answered_at is None:
        return "pending_unanswered"
    if (
        untracked_arena_deal
        or not grader_timeline_verified
        or earliest_first_shown_at is None
        or earliest_first_shown_at > answered_at
    ):
        return "unverified_missing_first_shown"
    return "blind_verified"


def project_unsealed_manifest(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return strictly unsealed metadata — never exposes ``sealed_payload``."""
    is_hist = bool(row["is_historical_backfill"])
    return {
        "trial_key": row["trial_key"],
        "batch_id": row["batch_id"],
        "snapshot_id": row["snapshot_id"],
        "schema_version": row["schema_version"],
        "item_count": int(row["item_count"]),
        "manifest_sha256": row["manifest_sha256"],
        "is_historical_backfill": is_hist,
        "provenance_mode": provenance_mode_for(is_hist),
        "frozen_at": format_utc_iso(row.get("frozen_at")),
        "historical_frozen_at": format_utc_iso(row.get("historical_frozen_at")),
        "sealed": True,
        "public_metadata": dict(row.get("public_metadata") or {}),
        "created_by": row.get("created_by") or "system",
    }


def project_sealed_manifest(
    row: Mapping[str, Any], *, digest_verified: bool
) -> dict[str, Any]:
    """Return full manifest including ``sealed_payload`` for authorized exports."""
    out = project_unsealed_manifest(row)
    out["sealed_payload"] = dict(row.get("sealed_payload") or {})
    out["digest_verified"] = bool(digest_verified)
    return out

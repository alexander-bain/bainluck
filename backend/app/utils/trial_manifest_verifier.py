"""Pure, offline, secret-free verifier for sealed research trial manifests (#16355 Slice 2).

Zero database, FastAPI, Redis, network, or local laptop secret dependencies.
Verifies:
1. Canonical SHA-256 digest integrity (key-permutation invariant, rejects NaN/Inf).
2. Complete item coverage (``item_count == len(items)``, every map key matches
   its inner ``item_key``, optional ``expected_item_keys`` exact match).
3. Pre-offer temporal ordering:
   - ``sealed_at < first_offered_at`` (when offered timestamp present)
   - ``sealed_at < first_graded_at`` (when graded timestamp present)
   - ``first_offered_at <= first_graded_at`` (when both present)
   - optional ``require_live_provenance=True`` rejects ``is_historical_backfill=True``.
4. Supports both:
   - Slice 1 exported ``research_trial_manifests`` JSON bundles (carrying ``sealed_payload``), and
   - Portable pre-offer JSON bundles (carrying ``trial_key``, ``sealed_at``, ``items``).

Deterministic exit codes:
- ``0``: PASS
- ``2``: malformed bundle / missing required field / invalid timestamp
- ``3``: SHA-256 digest mismatch (tampered content)
- ``4``: item coverage or key alignment error
- ``5``: pre-offer temporal ordering violation or disallowed historical backfill
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping

from app.utils.trial_manifest_contract import (
    BENCHMARK_AUDIT_SCHEMA_VERSION,
    BENCHMARK_STATUSES,
    SHA256_RE,
    ManifestValidationError,
    canonical_manifest_json,
    classify_benchmark_item,
    parse_utc_datetime,
    provenance_mode_for,
    validate_sealed_items,
    verify_row_digest,
)

EXIT_OK = 0
EXIT_MALFORMED = 2
EXIT_DIGEST_MISMATCH = 3
EXIT_COVERAGE_ERROR = 4
EXIT_TEMPORAL_ERROR = 5


def compute_portable_bundle_sha256(
    *,
    trial_key: str,
    sealed_at: str,
    items: Mapping[str, Any],
) -> str:
    """Canonical SHA-256 over ``trial_key`` + ``sealed_at`` + ``items``."""
    canonical_dt = parse_utc_datetime(sealed_at)
    if canonical_dt is None:
        raise ManifestValidationError(f"Invalid sealed_at timestamp: {sealed_at!r}")
    envelope = {
        "trial_key": trial_key,
        "sealed_at": canonical_dt.isoformat(),
        "items": dict(items),
    }
    return hashlib.sha256(
        canonical_manifest_json(envelope).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True)
class VerificationReport:
    ok: bool
    exit_code: int
    format: str
    trial_key: str | None
    manifest_sha256: str | None
    sealed_at: str | None
    item_count: int | None
    is_historical_backfill: bool
    checked_observations: int
    errors: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _fail(
    exit_code: int,
    errors: list[str],
    *,
    fmt: str = "unknown",
    trial_key: str | None = None,
    manifest_sha256: str | None = None,
    sealed_at: str | None = None,
    item_count: int | None = None,
    is_historical_backfill: bool = False,
    checked_observations: int = 0,
) -> VerificationReport:
    return VerificationReport(
        ok=False,
        exit_code=exit_code,
        format=fmt,
        trial_key=trial_key,
        manifest_sha256=manifest_sha256,
        sealed_at=sealed_at,
        item_count=item_count,
        is_historical_backfill=is_historical_backfill,
        checked_observations=checked_observations,
        errors=errors,
    )


_OFFER_TIME_FIELDS: tuple[str, ...] = ("first_offered_at", "first_shown_at")
_GRADE_TIME_FIELDS: tuple[str, ...] = ("first_graded_at", "first_answered_at")


def _parse_supplied_timestamps(
    mapping: Mapping[str, Any],
    field_names: tuple[str, ...],
    label: str,
) -> tuple[list[datetime], list[tuple[int, str]]]:
    """Validate every present non-null timestamp field without `or` masking.

    Rejects empty strings, whitespace-only strings, non-strings (ints/bools/dicts),
    and invalid ISO-8601 values with ``EXIT_MALFORMED`` (exit 2).
    """
    parsed: list[datetime] = []
    issues: list[tuple[int, str]] = []
    for field_name in field_names:
        if field_name not in mapping:
            continue
        raw = mapping[field_name]
        if raw is None:
            continue
        if not isinstance(raw, str) or not raw.strip():
            issues.append(
                (EXIT_MALFORMED, f"{label}: invalid {field_name} timestamp {raw!r}")
            )
            continue
        dt = parse_utc_datetime(raw)
        if dt is None:
            issues.append(
                (EXIT_MALFORMED, f"{label}: invalid {field_name} timestamp {raw!r}")
            )
            continue
        parsed.append(dt)
    return parsed, issues


def _min_dt(current: datetime | None, candidate: datetime | None) -> datetime | None:
    if candidate is None:
        return current
    if current is None or candidate < current:
        return candidate
    return current


def _check_ordering(
    label: str,
    sealed_dt: datetime,
    offered_dts: list[datetime],
    graded_dts: list[datetime],
) -> list[tuple[int, str]]:
    """Return list of ``(exit_code, message)`` violations for one record."""
    issues: list[tuple[int, str]] = []
    for offered_dt in offered_dts:
        if not (sealed_dt < offered_dt):
            issues.append(
                (
                    EXIT_TEMPORAL_ERROR,
                    f"{label}: sealed_at ({sealed_dt.isoformat()}) must be strictly before "
                    f"first_offered_at ({offered_dt.isoformat()})",
                )
            )
    for graded_dt in graded_dts:
        if not (sealed_dt < graded_dt):
            issues.append(
                (
                    EXIT_TEMPORAL_ERROR,
                    f"{label}: sealed_at ({sealed_dt.isoformat()}) must be strictly before "
                    f"first_graded_at ({graded_dt.isoformat()})",
                )
            )
    if offered_dts and graded_dts:
        earliest_offer = min(offered_dts)
        earliest_grade = min(graded_dts)
        if not (earliest_offer <= earliest_grade):
            issues.append(
                (
                    EXIT_TEMPORAL_ERROR,
                    f"{label}: first_offered_at ({earliest_offer.isoformat()}) must be <= "
                    f"first_graded_at ({earliest_grade.isoformat()})",
                )
            )
    return issues


def _extract_observation_records(
    bundle: Mapping[str, Any],
) -> list[tuple[str, str | int, str | None, Mapping[str, Any]]]:
    """Return ``(field_name, index_or_key, outer_key, entry)`` without hiding conflicts."""
    records: list[tuple[str, str | int, str | None, Mapping[str, Any]]] = []
    for field_name in ("observations", "grades", "offers"):
        raw = bundle.get(field_name)
        if raw is None:
            continue
        if isinstance(raw, list):
            for idx, entry in enumerate(raw):
                if not isinstance(entry, Mapping):
                    raise ValueError(f"{field_name} entries must be JSON objects")
                records.append((field_name, idx, None, entry))
        elif isinstance(raw, Mapping):
            for k, entry in raw.items():
                if not isinstance(k, str) or not k.strip():
                    raise ValueError(f"{field_name} map keys must be non-empty strings")
                if not isinstance(entry, Mapping):
                    raise ValueError(f"{field_name}[{k!r}] must be a JSON object")
                records.append((field_name, k, k, entry))
        else:
            raise ValueError(f"{field_name} must be a list or mapping")
    return records


_FORBIDDEN_BENCHMARK_PII_KEYS = frozenset(
    {"grader", "email", "user_id", "username", "grader_email", "raw_grader"}
)


def _find_benchmark_pii_keys(value: Any, _path: str = "$") -> list[str]:
    hits: list[str] = []
    if isinstance(value, Mapping):
        for k, v in value.items():
            key_str = str(k)
            cur = f"{_path}.{key_str}"
            if key_str.strip().lower() in _FORBIDDEN_BENCHMARK_PII_KEYS:
                hits.append(cur)
            hits.extend(_find_benchmark_pii_keys(v, cur))
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            hits.extend(_find_benchmark_pii_keys(item, f"{_path}[{idx}]"))
    return hits


def verify_joined_benchmark_bundle(
    bundle: Mapping[str, Any],
    *,
    expected_item_keys: Iterable[str] | None = None,
    require_live_provenance: bool = False,
) -> VerificationReport:
    """Verify a ``research-trial-benchmark-audit/v1`` bundle offline without secrets."""
    fmt = "joined_benchmark_audit"
    trial_key = bundle.get("trial_key")
    if not isinstance(trial_key, str) or not trial_key.strip():
        return _fail(EXIT_MALFORMED, ["Missing or invalid trial_key."], fmt=fmt)

    stored_sha = bundle.get("manifest_sha256")
    if not isinstance(stored_sha, str) or not SHA256_RE.match(stored_sha):
        return _fail(
            EXIT_DIGEST_MISMATCH,
            ["manifest_sha256 must be a 64-character lowercase hex digest."],
            fmt=fmt,
            trial_key=trial_key,
        )

    is_historical = bundle.get("is_historical_backfill", False)
    if type(is_historical) is not bool:
        return _fail(
            EXIT_MALFORMED,
            ["is_historical_backfill must be a boolean."],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
        )

    expected_mode = provenance_mode_for(is_historical)
    if bundle.get("provenance_mode") != expected_mode:
        return _fail(
            EXIT_TEMPORAL_ERROR,
            [f"provenance_mode ({bundle.get('provenance_mode')!r}) must match {expected_mode!r}."],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            is_historical_backfill=is_historical,
        )

    sealed_dt = parse_utc_datetime(bundle.get("sealed_at"))
    if sealed_dt is None:
        return _fail(
            EXIT_MALFORMED,
            ["Missing or invalid sealed_at timestamp."],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            is_historical_backfill=is_historical,
        )
    sealed_iso = sealed_dt.isoformat()

    raw_count = bundle.get("item_count")
    items = bundle.get("items")
    if type(raw_count) is not int or raw_count < 1:
        return _fail(
            EXIT_COVERAGE_ERROR,
            ["item_count must be an integer >= 1."],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            is_historical_backfill=is_historical,
        )
    if not isinstance(items, Mapping) or len(items) != raw_count:
        actual = len(items) if isinstance(items, Mapping) else None
        return _fail(
            EXIT_COVERAGE_ERROR,
            [f"item_count ({raw_count}) does not match len(items) ({actual})."],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            item_count=raw_count,
            is_historical_backfill=is_historical,
        )

    # Zero grader PII keys allowed anywhere in a benchmark audit bundle.
    pii_hits = _find_benchmark_pii_keys(items)
    if pii_hits:
        return _fail(
            EXIT_MALFORMED,
            [f"Forbidden grader PII keys present: {', '.join(pii_hits)}"],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            item_count=raw_count,
            is_historical_backfill=is_historical,
        )

    # If a sealed_payload was embedded, verify its SHA-256 digest too.
    if "sealed_payload" in bundle:
        if not isinstance(bundle.get("sealed_payload"), Mapping) or not verify_row_digest(bundle):
            return _fail(
                EXIT_DIGEST_MISMATCH,
                ["Embedded sealed_payload failed SHA-256 verification."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )

    req_keys_raw = (
        expected_item_keys
        if expected_item_keys is not None
        else bundle.get("expected_item_keys")
    )
    if req_keys_raw is not None:
        if isinstance(req_keys_raw, (str, bytes)):
            return _fail(
                EXIT_MALFORMED,
                ["expected_item_keys must be a list/set of strings."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )
        expected_set = {str(k).strip() for k in req_keys_raw if str(k).strip()}
        actual_set = set(items.keys())
        if expected_set != actual_set:
            missing = sorted(expected_set - actual_set)
            extra = sorted(actual_set - expected_set)
            parts = []
            if missing:
                parts.append(f"missing={missing}")
            if extra:
                parts.append(f"extra={extra}")
            return _fail(
                EXIT_COVERAGE_ERROR,
                [f"Item coverage mismatch: {', '.join(parts)}"],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )

    if require_live_provenance and is_historical:
        return _fail(
            EXIT_TEMPORAL_ERROR,
            ["Historical backfill benchmark bundle cannot satisfy --require-live provenance."],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            item_count=raw_count,
            is_historical_backfill=is_historical,
        )

    recomputed_counts: dict[str, int] = {status: 0 for status in BENCHMARK_STATUSES}
    for map_key, entry in items.items():
        if not isinstance(entry, Mapping):
            return _fail(
                EXIT_MALFORMED,
                [f"items[{map_key!r}] must be a JSON object."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )
        inner_key = entry.get("item_key")
        if inner_key != map_key:
            return _fail(
                EXIT_COVERAGE_ERROR,
                [f"items[{map_key!r}].item_key ({inner_key!r}) must match map key."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )
        shown_raw = entry.get("earliest_first_shown_at")
        ans_raw = entry.get("answered_at")
        shown_dt = parse_utc_datetime(shown_raw) if shown_raw is not None else None
        ans_dt = parse_utc_datetime(ans_raw) if ans_raw is not None else None
        if shown_raw is not None and shown_dt is None:
            return _fail(
                EXIT_MALFORMED,
                [f"items[{map_key!r}]: invalid earliest_first_shown_at {shown_raw!r}"],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )
        if ans_raw is not None and ans_dt is None:
            return _fail(
                EXIT_MALFORMED,
                [f"items[{map_key!r}]: invalid answered_at {ans_raw!r}"],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )
        untracked = bool(entry.get("untracked_arena_deal", False))
        raw_gtv = entry.get("grader_timeline_verified", True)
        if not isinstance(raw_gtv, bool):
            return _fail(
                EXIT_MALFORMED,
                [f"items[{map_key!r}]: grader_timeline_verified must be a boolean."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
                checked_observations=len(items),
            )
        expected_status = classify_benchmark_item(
            is_historical_backfill=is_historical,
            sealed_at=sealed_dt,
            earliest_first_shown_at=shown_dt,
            answered_at=ans_dt,
            untracked_arena_deal=untracked,
            grader_timeline_verified=raw_gtv,
        )
        claimed_status = entry.get("status")
        if claimed_status != expected_status:
            return _fail(
                EXIT_TEMPORAL_ERROR,
                [
                    f"items[{map_key!r}]: claimed status {claimed_status!r} does not match "
                    f"recomputed status {expected_status!r}."
                ],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
                checked_observations=len(items),
            )
        recomputed_counts[expected_status] += 1

    claimed_counts = bundle.get("counts")
    if not isinstance(claimed_counts, Mapping) or dict(claimed_counts) != recomputed_counts:
        return _fail(
            EXIT_COVERAGE_ERROR,
            [
                f"Aggregate counts mismatch: claimed={dict(claimed_counts) if isinstance(claimed_counts, Mapping) else claimed_counts!r} "
                f"vs recomputed={recomputed_counts!r}."
            ],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            item_count=raw_count,
            is_historical_backfill=is_historical,
            checked_observations=len(items),
        )

    expected_complete = all(
        entry.get("answered_at") is not None for entry in items.values()
    )
    if bundle.get("complete") is not expected_complete:
        return _fail(
            EXIT_COVERAGE_ERROR,
            [
                f"complete ({bundle.get('complete')!r}) must equal {expected_complete} "
                "(answer coverage across all items)."
            ],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            item_count=raw_count,
            is_historical_backfill=is_historical,
            checked_observations=len(items),
        )

    expected_blind_credit = 0 if is_historical else recomputed_counts["blind_verified"]
    if bundle.get("blind_credit_eligible") != expected_blind_credit:
        return _fail(
            EXIT_TEMPORAL_ERROR,
            [
                f"blind_credit_eligible ({bundle.get('blind_credit_eligible')!r}) "
                f"must equal {expected_blind_credit}."
            ],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            item_count=raw_count,
            is_historical_backfill=is_historical,
            checked_observations=len(items),
        )

    return VerificationReport(
        ok=True,
        exit_code=EXIT_OK,
        format=fmt,
        trial_key=trial_key,
        manifest_sha256=stored_sha,
        sealed_at=sealed_iso,
        item_count=raw_count,
        is_historical_backfill=is_historical,
        checked_observations=len(items),
        errors=[],
    )


def verify_manifest_bundle(
    bundle: Any,
    *,
    expected_item_keys: Iterable[str] | None = None,
    require_live_provenance: bool = False,
) -> VerificationReport:
    """Verify an exported, portable, or joined-benchmark manifest bundle offline without secrets."""
    if not isinstance(bundle, Mapping):
        return _fail(EXIT_MALFORMED, ["Bundle root must be a JSON object."])

    # Reject NaN/Infinity anywhere in the bundle before reading fields.
    try:
        canonical_manifest_json(bundle)
    except ManifestValidationError as exc:
        return _fail(EXIT_MALFORMED, [str(exc)])

    if bundle.get("schema_version") == BENCHMARK_AUDIT_SCHEMA_VERSION:
        return verify_joined_benchmark_bundle(
            bundle,
            expected_item_keys=expected_item_keys,
            require_live_provenance=require_live_provenance,
        )

    trial_key = bundle.get("trial_key")
    if not isinstance(trial_key, str) or not trial_key.strip():
        return _fail(EXIT_MALFORMED, ["Missing or invalid trial_key."])

    stored_sha = bundle.get("manifest_sha256")
    if not isinstance(stored_sha, str) or not SHA256_RE.match(stored_sha):
        return _fail(
            EXIT_DIGEST_MISMATCH,
            ["manifest_sha256 must be a 64-character lowercase hex digest."],
            trial_key=trial_key,
        )

    is_historical = bundle.get("is_historical_backfill", False)
    if type(is_historical) is not bool:
        return _fail(
            EXIT_MALFORMED,
            ["is_historical_backfill must be a boolean."],
            trial_key=trial_key,
            manifest_sha256=stored_sha,
        )

    if "sealed_payload" in bundle:
        fmt = "exported_db_manifest"
        sealed_payload = bundle.get("sealed_payload")
        if not isinstance(sealed_payload, Mapping):
            return _fail(
                EXIT_MALFORMED,
                ["sealed_payload must be a JSON object."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                is_historical_backfill=is_historical,
            )
        raw_count = bundle.get("item_count")
        if type(raw_count) is not int or raw_count < 1:
            return _fail(
                EXIT_COVERAGE_ERROR,
                ["item_count must be an integer >= 1."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                is_historical_backfill=is_historical,
            )
        sealed_raw = (
            bundle.get("historical_frozen_at")
            if is_historical
            else bundle.get("frozen_at")
        )
        sealed_dt = (
            parse_utc_datetime(sealed_raw)
            if isinstance(sealed_raw, str) and sealed_raw.strip()
            else None
        )
        if sealed_dt is None:
            return _fail(
                EXIT_MALFORMED,
                ["Missing or invalid frozen_at / historical_frozen_at timestamp."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )
        sealed_iso = sealed_dt.isoformat()

        # Check coverage & key alignment before digest (clearer diagnostics on omissions).
        try:
            validate_sealed_items(raw_count, sealed_payload)
        except ManifestValidationError as exc:
            return _fail(
                EXIT_COVERAGE_ERROR,
                [str(exc)],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )
        items = sealed_payload["items"]

        if not verify_row_digest(bundle):
            return _fail(
                EXIT_DIGEST_MISMATCH,
                ["SHA-256 digest mismatch against canonical exported manifest envelope."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )
        item_count = raw_count
    else:
        fmt = "portable_pre_offer"
        if "sealed_at" in bundle and bundle["sealed_at"] is not None:
            sealed_raw = bundle["sealed_at"]
        else:
            sealed_raw = bundle.get("frozen_at")
        sealed_dt = (
            parse_utc_datetime(sealed_raw)
            if isinstance(sealed_raw, str) and sealed_raw.strip()
            else None
        )
        if sealed_dt is None:
            return _fail(
                EXIT_MALFORMED,
                ["Missing or invalid sealed_at timestamp."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                is_historical_backfill=is_historical,
            )
        sealed_iso = sealed_dt.isoformat()

        items = bundle.get("items")
        if not isinstance(items, Mapping) or not items:
            return _fail(
                EXIT_COVERAGE_ERROR,
                ["Portable bundle must contain a non-empty 'items' mapping."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                is_historical_backfill=is_historical,
            )
        raw_count = bundle.get("item_count", len(items))
        if type(raw_count) is not int or raw_count < 1:
            return _fail(
                EXIT_COVERAGE_ERROR,
                ["item_count must be an integer >= 1."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                is_historical_backfill=is_historical,
            )
        try:
            validate_sealed_items(raw_count, {"items": items})
        except ManifestValidationError as exc:
            return _fail(
                EXIT_COVERAGE_ERROR,
                [str(exc)],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )
        recomputed = compute_portable_bundle_sha256(
            trial_key=trial_key,
            sealed_at=sealed_iso,
            items=items,
        )
        if recomputed != stored_sha:
            return _fail(
                EXIT_DIGEST_MISMATCH,
                ["SHA-256 digest mismatch against canonical trial_key + sealed_at + items."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=raw_count,
                is_historical_backfill=is_historical,
            )
        item_count = raw_count

    # Check expected item key coverage if provided externally or embedded.
    req_keys_raw = (
        expected_item_keys
        if expected_item_keys is not None
        else bundle.get("expected_item_keys")
    )
    if req_keys_raw is not None:
        if not isinstance(req_keys_raw, (list, tuple, set, frozenset)):
            return _fail(
                EXIT_MALFORMED,
                ["expected_item_keys must be a list/set of non-empty strings."],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=item_count,
                is_historical_backfill=is_historical,
            )
        expected_set: set[str] = set()
        for idx, k in enumerate(req_keys_raw):
            if not isinstance(k, str) or not k.strip():
                return _fail(
                    EXIT_MALFORMED,
                    [f"expected_item_keys[{idx}] must be a non-empty string, got {k!r}."],
                    fmt=fmt,
                    trial_key=trial_key,
                    manifest_sha256=stored_sha,
                    sealed_at=sealed_iso,
                    item_count=item_count,
                    is_historical_backfill=is_historical,
                )
            expected_set.add(k.strip())
        actual_set = set(items.keys())
        missing = sorted(expected_set - actual_set)
        extra = sorted(actual_set - expected_set)
        if missing or extra:
            parts = []
            if missing:
                parts.append(f"missing={missing}")
            if extra:
                parts.append(f"extra={extra}")
            return _fail(
                EXIT_COVERAGE_ERROR,
                [f"Item coverage mismatch: {', '.join(parts)}"],
                fmt=fmt,
                trial_key=trial_key,
                manifest_sha256=stored_sha,
                sealed_at=sealed_iso,
                item_count=item_count,
                is_historical_backfill=is_historical,
            )

    if require_live_provenance and is_historical:
        return _fail(
            EXIT_TEMPORAL_ERROR,
            ["Historical backfill bundle cannot satisfy --require-live provenance."],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            item_count=item_count,
            is_historical_backfill=is_historical,
        )

    # Top-level temporal ordering (validating every supplied timestamp field).
    top_offered, top_off_issues = _parse_supplied_timestamps(
        bundle, _OFFER_TIME_FIELDS, "bundle"
    )
    top_graded, top_grd_issues = _parse_supplied_timestamps(
        bundle, _GRADE_TIME_FIELDS, "bundle"
    )
    top_issues = [*top_off_issues, *top_grd_issues]
    if not top_issues:
        top_issues.extend(_check_ordering("bundle", sealed_dt, top_offered, top_graded))
    if top_issues:
        first_code = top_issues[0][0]
        return _fail(
            first_code,
            [m for _c, m in top_issues],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            item_count=item_count,
            is_historical_backfill=is_historical,
        )

    # Per-observation coverage, map-key alignment, & cross-record temporal ordering.
    try:
        obs_records = _extract_observation_records(bundle)
    except ValueError as err:
        return _fail(
            EXIT_MALFORMED,
            [str(err)],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            item_count=item_count,
            is_historical_backfill=is_historical,
        )

    obs_issues: list[tuple[int, str]] = []
    earliest_offered_by_item: dict[str, datetime] = {}
    earliest_graded_by_item: dict[str, datetime] = {}

    for field_name, ref, outer_key, rec in obs_records:
        label = f"{field_name}[{ref!r}]"
        if outer_key is not None:
            if outer_key not in items:
                obs_issues.append(
                    (
                        EXIT_COVERAGE_ERROR,
                        f"{label}: outer key {outer_key!r} not present in sealed items",
                    )
                )
                continue
            if "item_key" in rec and rec["item_key"] != outer_key:
                obs_issues.append(
                    (
                        EXIT_COVERAGE_ERROR,
                        f"{label}: outer key {outer_key!r} disagrees with inner item_key {rec['item_key']!r}",
                    )
                )
                continue
            ikey = outer_key
        else:
            ikey = rec.get("item_key")
            if not isinstance(ikey, str) or ikey not in items:
                obs_issues.append(
                    (
                        EXIT_COVERAGE_ERROR,
                        f"{label}: item_key {ikey!r} not present in sealed items",
                    )
                )
                continue

        rec_label = f"{label}({ikey})"
        rec_offered, off_issues = _parse_supplied_timestamps(
            rec, _OFFER_TIME_FIELDS, rec_label
        )
        rec_graded, grd_issues = _parse_supplied_timestamps(
            rec, _GRADE_TIME_FIELDS, rec_label
        )
        obs_issues.extend(off_issues)
        obs_issues.extend(grd_issues)
        obs_issues.extend(_check_ordering(rec_label, sealed_dt, rec_offered, rec_graded))

        for odt in rec_offered:
            prev = earliest_offered_by_item.get(ikey)
            earliest_offered_by_item[ikey] = _min_dt(prev, odt) or odt
        for gdt in rec_graded:
            prev = earliest_graded_by_item.get(ikey)
            earliest_graded_by_item[ikey] = _min_dt(prev, gdt) or gdt

    # Cross-record invariant: earliest offered_at <= earliest graded_at per item.
    for ikey in sorted(set(earliest_offered_by_item) & set(earliest_graded_by_item)):
        first_offer = earliest_offered_by_item[ikey]
        first_grade = earliest_graded_by_item[ikey]
        if not (first_offer <= first_grade):
            obs_issues.append(
                (
                    EXIT_TEMPORAL_ERROR,
                    f"item {ikey!r}: earliest offered ({first_offer.isoformat()}) must be <= "
                    f"earliest graded ({first_grade.isoformat()})",
                )
            )

    if obs_issues:
        first_code = obs_issues[0][0]
        return _fail(
            first_code,
            [m for _c, m in obs_issues],
            fmt=fmt,
            trial_key=trial_key,
            manifest_sha256=stored_sha,
            sealed_at=sealed_iso,
            item_count=item_count,
            is_historical_backfill=is_historical,
            checked_observations=len(obs_records),
        )

    return VerificationReport(
        ok=True,
        exit_code=EXIT_OK,
        format=fmt,
        trial_key=trial_key,
        manifest_sha256=stored_sha,
        sealed_at=sealed_iso,
        item_count=item_count,
        is_historical_backfill=is_historical,
        checked_observations=len(obs_records),
        errors=[],
    )


def verify_manifest_json_text(
    raw_text: str,
    *,
    expected_item_keys: Iterable[str] | None = None,
    require_live_provenance: bool = False,
) -> VerificationReport:
    """Parse JSON strictly (rejecting NaN/Infinity) and verify offline."""
    def _reject_constant(token: str) -> None:
        raise ValueError(f"Non-standard JSON constant {token!r} is forbidden")

    try:
        parsed = json.loads(raw_text, parse_constant=_reject_constant)
    except ValueError as err:
        return _fail(EXIT_MALFORMED, [f"Invalid JSON input: {err}"])

    return verify_manifest_bundle(
        parsed,
        expected_item_keys=expected_item_keys,
        require_live_provenance=require_live_provenance,
    )

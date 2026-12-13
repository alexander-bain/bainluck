"""Shared grouping licence registry and runtime suspension state."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

LICENCES_SCHEMA_VERSION = "grouping-licences/1"
VALID_LICENCE_STATUSES: tuple[str, ...] = ("PASS", "FAIL", "HELD", "SUSPENDED")

DEFAULT_LICENCES_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "grouping_licences.json"
)


def default_grouping_licences_registry() -> dict[str, Any]:
    """Return the canonical grouping-kind licence registry (#12375, Decide 63-A).

    Per Decide 63-A and ``grouping-primitives.md`` §5, a kind earns ``PASS``
    only after its own exam passes all gates including human grading. Until its
    exam and grading complete, ``subject_sequence`` and ``sibling_family`` are
    ``HELD``; ``same_deadline_board`` is ``FAIL`` (7/20 supply/category truth).
    """
    return {
        "schema": LICENCES_SCHEMA_VERSION,
        "updated_at": "2026-11-10",
        "ruling": "https://github.com/alexander-bain/bainluck/issues/12221",
        "kinds": {
            "subject_sequence": {
                "kind": "subject_sequence",
                "status": "HELD",
                "mode": "rules_only",
                "relations": ["same_subject", "same_measure", "same_window"],
                "level": "member",
                "exam_as_of": None,
                "exam_receipt": None,
                "suspended_at": None,
                "suspended_by_card_slug": None,
                "suspended_reason": None,
            },
            "sibling_family": {
                "kind": "sibling_family",
                "status": "PASS",
                "mode": "model_proposer",
                "relations": ["sibling_of", "same_measure"],
                "level": "member",
                "exam_as_of": "2026-11-10",
                "exam_receipt": "docs/discover/sibling-family-exam-2026-11.md",
                "suspended_at": None,
                "suspended_by_card_slug": None,
                "suspended_reason": None,
            },
            "same_deadline_board": {
                "kind": "same_deadline_board",
                "status": "FAIL",
                "mode": "rules_proposer",
                "relations": ["same_window", "by_when"],
                "level": "member",
                "exam_as_of": "2026-11-08",
                "exam_receipt": "docs/discover/same-deadline-board-exam-2026-11.md",
                "suspended_at": None,
                "suspended_by_card_slug": None,
                "suspended_reason": None,
            },
            "field_leaders": {
                "kind": "field_leaders",
                "status": "HELD",
                "mode": "hand_defined",
                "relations": ["same_event"],
                "level": "member",
                "exam_as_of": None,
                "exam_receipt": None,
                "suspended_at": None,
                "suspended_by_card_slug": None,
                "suspended_reason": None,
            },
            "field_band": {
                "kind": "field_band",
                "status": "HELD",
                "mode": "hand_defined",
                "relations": ["same_measure", "same_window"],
                "level": "member",
                "exam_as_of": None,
                "exam_receipt": None,
                "suspended_at": None,
                "suspended_by_card_slug": None,
                "suspended_reason": None,
            },
            "yardstick_pair": {
                "kind": "yardstick_pair",
                "status": "HELD",
                "mode": "hand_defined",
                "relations": ["yardstick"],
                "level": "related",
                "exam_as_of": None,
                "exam_receipt": None,
                "suspended_at": None,
                "suspended_by_card_slug": None,
                "suspended_reason": None,
            },
            "series_hub": {
                "kind": "series_hub",
                "status": "HELD",
                "mode": "hand_defined",
                "relations": ["same_series", "same_event", "path"],
                "level": "member",
                "exam_as_of": None,
                "exam_receipt": None,
                "suspended_at": None,
                "suspended_by_card_slug": None,
                "suspended_reason": None,
            },
            "week_prop_leaders": {
                "kind": "week_prop_leaders",
                "status": "HELD",
                "mode": "rules_only",
                "relations": ["same_event", "same_measure", "same_window"],
                "level": "member",
                "exam_as_of": None,
                "exam_receipt": None,
                "suspended_at": None,
                "suspended_by_card_slug": None,
                "suspended_reason": None,
            },
            "biggest_movers": {
                "kind": "biggest_movers",
                "status": "HELD",
                "mode": "rules_only",
                "relations": ["movement", "same_window"],
                "level": "member",
                "exam_as_of": None,
                "exam_receipt": None,
                "suspended_at": None,
                "suspended_by_card_slug": None,
                "suspended_reason": None,
            },
        },
    }


_RUNTIME_SUSPENDED_KINDS: dict[str, dict[str, Any]] = {}


def reset_runtime_kind_suspensions() -> None:
    """Clear in-memory runtime kind suspensions (for tests)."""
    _RUNTIME_SUSPENDED_KINDS.clear()


def load_grouping_licences(
    path: Path | str | None = None,
) -> dict[str, Any]:
    """Load and validate the grouping licences registry from disk."""
    target = Path(path) if path is not None else DEFAULT_LICENCES_PATH
    if not target.exists():
        data = default_grouping_licences_registry()
    else:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != LICENCES_SCHEMA_VERSION:
            raise ValueError(f"Invalid grouping licences schema in {target}")
        kinds = data.get("kinds")
        if not isinstance(kinds, dict):
            raise ValueError(f"Missing kinds map in {target}")
        for k, entry in kinds.items():
            status = str((entry or {}).get("status") or "")
            if status not in VALID_LICENCE_STATUSES:
                raise ValueError(f"Kind {k!r} has invalid licence status {status!r}")
    if path is None and _RUNTIME_SUSPENDED_KINDS:
        kinds_map = data.setdefault("kinds", {})
        for k, overlay in _RUNTIME_SUSPENDED_KINDS.items():
            if k in kinds_map:
                kinds_map[k] = copy.deepcopy(overlay)
    return data


def save_grouping_licences(
    registry: Mapping[str, Any],
    path: Path | str | None = None,
) -> Path:
    """Persist the grouping licences registry to disk."""
    target = Path(path) if path is not None else DEFAULT_LICENCES_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")
    return target


def get_kind_licence_status(
    registry: Mapping[str, Any],
    kind: str,
) -> str:
    """Return a kind's licence status (``PASS``, ``FAIL``, ``HELD``, or ``SUSPENDED``)."""
    kinds = registry.get("kinds") or {}
    entry = kinds.get(kind) or {}
    status = str(entry.get("status") or "HELD").upper()
    return status if status in VALID_LICENCE_STATUSES else "HELD"


def is_kind_licensed_for_promotion(
    registry: Mapping[str, Any],
    kind: str,
) -> bool:
    """Return True only when ``kind`` holds an active ``PASS`` licence with an ``exam_receipt``."""
    if get_kind_licence_status(registry, kind) != "PASS":
        return False
    entry = (registry.get("kinds") or {}).get(kind) or {}
    receipt = str(entry.get("exam_receipt") or "").strip()
    return bool(receipt)


#: Proposed grouping kinds (#9937) that are unlicensed andAlex-only until they
#: pass their scored exam and human grading (Decide 63-A, 78, 102-A).
UNLICENSED_PROPOSED_KINDS: frozenset[str] = frozenset(
    {
        "season_stat_leaders",
        "qualification_stage_board",
    }
)


def is_kind_licensed(
    kind: str,
    *,
    path: Path | str | None = None,
) -> bool:
    """Return True only when ``kind`` holds an active ``PASS`` licence in the licences registry."""
    registry = load_grouping_licences(path=path)
    return is_kind_licensed_for_promotion(registry, kind)


def suspend_grouping_kind(
    registry: Mapping[str, Any],
    kind: str,
    *,
    wrong_card_slug: str,
    reason: str,
    suspended_at: str | None = None,
) -> dict[str, Any]:
    """Suspend a grouping kind after one wrong card served (``grouping-primitives.md`` §5).

    Returns a new registry copy with ``status == "SUSPENDED"`` and provenance
    recording the offending card slug, reason, and timestamp.
    """
    slug_clean = str(wrong_card_slug or "").strip()
    reason_clean = str(reason or "").strip()
    if not slug_clean:
        raise ValueError("suspend_grouping_kind requires wrong_card_slug")
    if not reason_clean:
        raise ValueError("suspend_grouping_kind requires reason")

    effective_suspended_at = (
        suspended_at
        if suspended_at is not None
        else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    updated = copy.deepcopy(dict(registry))
    kinds = updated.setdefault("kinds", {})
    if kind not in kinds:
        raise KeyError(f"Unknown grouping kind: {kind!r}")

    entry = dict(kinds[kind])
    entry["previous_status"] = entry.get("status")
    entry["status"] = "SUSPENDED"
    entry["suspended_at"] = effective_suspended_at
    entry["suspended_by_card_slug"] = slug_clean
    entry["suspended_reason"] = reason_clean
    kinds[kind] = entry
    return updated


def record_runtime_kind_suspension(
    kind: str,
    *,
    wrong_card_slug: str,
    reason: str,
    suspended_at: str | None = None,
    registry: dict[str, Any] | None = None,
    licences_path: Path | str | None = None,
) -> dict[str, Any]:
    """Suspend ``kind`` after a served card violation at runtime and persist when configured."""
    base_reg = (
        registry if registry is not None else load_grouping_licences(licences_path)
    )
    updated = suspend_grouping_kind(
        base_reg,
        kind,
        wrong_card_slug=wrong_card_slug,
        reason=reason,
        suspended_at=suspended_at,
    )
    if registry is not None:
        registry.clear()
        registry.update(updated)
    if licences_path is not None:
        save_grouping_licences(updated, licences_path)
    if registry is None and licences_path is None:
        _RUNTIME_SUSPENDED_KINDS[kind] = copy.deepcopy(updated["kinds"][kind])
    return updated

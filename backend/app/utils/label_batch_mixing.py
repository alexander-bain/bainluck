"""Shared batch-mixing and reliability helpers for 506: A and 507: B (#11996).

Kept dependency-free (stdlib only) so both the unified labeling surface (506: A)
and the `/guess` find-the-mistake flow (507: B) use one deterministic mixing rule
and one set of catch-rate / false-alarm-rate / peer-agreement calculations.
"""

from __future__ import annotations

import hashlib
from typing import Any, Iterable, Mapping

_CHECK_SECRET_FIELDS: tuple[str, ...] = (
    "check_kind",
    "expected_answer",
    "accepted_catch_answers",
    "false_alarm_answers",
    "check_explanation",
)


def _deterministic_sort_token(item_key: str, seed: str) -> str:
    payload = f"{seed}:{item_key}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _interleave_spread_indices(total_slots: int, check_count: int) -> list[int]:
    """Return sorted 0-based slot indices spread evenly across `total_slots`."""
    if check_count <= 0 or total_slots <= 0:
        return []
    step = total_slots / (check_count + 1)
    used: set[int] = set()
    indices: list[int] = []
    for k in range(1, check_count + 1):
        idx = int(round(k * step)) - 1
        idx = max(0, min(total_slots - 1, idx))
        while idx in used and idx + 1 < total_slots:
            idx += 1
        while idx in used and idx - 1 >= 0:
            idx -= 1
        used.add(idx)
        indices.append(idx)
    return sorted(indices)


def mix_batch_items(
    real_items: Iterable[Mapping[str, Any]],
    *,
    planted_items: Iterable[Mapping[str, Any]] = (),
    known_clean_items: Iterable[Mapping[str, Any]] = (),
    seed: str,
    first_slot_real: bool = True,
) -> list[dict[str, Any]]:
    """Deterministically mix real cards with planted and known-clean check cards.

    Planted and known-clean cards are alternated and evenly spaced across the
    batch rather than clumped together. When `first_slot_real` is True and at
    least one real card exists, slot 1 is reserved for a real card. Each output
    dict gets a 1-based ``position``.
    """
    reals = sorted(
        (dict(item) for item in real_items),
        key=lambda item: _deterministic_sort_token(str(item["item_key"]), f"{seed}:real"),
    )
    planted = sorted(
        (dict(item, check_kind="planted") for item in planted_items),
        key=lambda item: _deterministic_sort_token(str(item["item_key"]), f"{seed}:planted"),
    )
    known_clean = sorted(
        (dict(item, check_kind="known_clean") for item in known_clean_items),
        key=lambda item: _deterministic_sort_token(str(item["item_key"]), f"{seed}:clean"),
    )

    checks: list[dict[str, Any]] = []
    pi = 0
    ki = 0
    while pi < len(planted) or ki < len(known_clean):
        if pi < len(planted):
            checks.append(planted[pi])
            pi += 1
        if ki < len(known_clean):
            checks.append(known_clean[ki])
            ki += 1

    if not checks:
        out = reals
    elif not reals:
        out = checks
    else:
        lead = [reals[0]] if first_slot_real else []
        remaining_reals = reals[1:] if first_slot_real else reals
        tail_total = len(remaining_reals) + len(checks)
        check_slots = set(_interleave_spread_indices(tail_total, len(checks)))
        mixed_tail: list[dict[str, Any]] = []
        r_idx = 0
        c_idx = 0
        for pos in range(tail_total):
            if pos in check_slots and c_idx < len(checks):
                mixed_tail.append(checks[c_idx])
                c_idx += 1
            elif r_idx < len(remaining_reals):
                mixed_tail.append(remaining_reals[r_idx])
                r_idx += 1
            elif c_idx < len(checks):
                mixed_tail.append(checks[c_idx])
                c_idx += 1
        out = lead + mixed_tail

    return [{**item, "position": idx} for idx, item in enumerate(out, start=1)]


def strip_check_answers(items: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Remove server-only check-card answers and kinds before sending to a client."""
    cleaned: list[dict[str, Any]] = []
    for item in items:
        copy = {k: v for k, v in item.items() if k not in _CHECK_SECRET_FIELDS}
        cleaned.append(copy)
    return cleaned


def score_labeler_checks(
    answers_by_key: Mapping[str, str],
    check_specs_by_key: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Compute catch rate on planted cards and false-alarm rate on known-clean cards."""
    planted_seen = 0
    planted_caught = 0
    known_clean_seen = 0
    false_alarms = 0
    known_total = 0
    known_exact_matches = 0

    for item_key, spec in check_specs_by_key.items():
        raw_ans = answers_by_key.get(item_key)
        if not raw_ans:
            continue
        ans = str(raw_ans).strip().lower()
        kind = str(spec.get("check_kind") or "").strip().lower()
        expected = str(spec.get("expected_answer") or "").strip().lower()
        if expected:
            known_total += 1
            if ans == expected:
                known_exact_matches += 1

        if kind == "planted":
            planted_seen += 1
            caught_set = {
                str(a).strip().lower()
                for a in (spec.get("accepted_catch_answers") or (() if not expected else (expected,)))
            }
            if ans in caught_set:
                planted_caught += 1
        elif kind == "known_clean":
            known_clean_seen += 1
            alarm_set = {
                str(a).strip().lower()
                for a in (spec.get("false_alarm_answers") or ())
            }
            if ans in alarm_set:
                false_alarms += 1

    return {
        "planted_seen": planted_seen,
        "planted_caught": planted_caught,
        "catch_rate": round(planted_caught / planted_seen, 4) if planted_seen else None,
        "known_clean_seen": known_clean_seen,
        "false_alarms": false_alarms,
        "false_alarm_rate": round(false_alarms / known_clean_seen, 4) if known_clean_seen else None,
        "known_total": known_total,
        "known_exact_matches": known_exact_matches,
        "known_accuracy": round(known_exact_matches / known_total, 4) if known_total else None,
    }


def compute_check_score(checks: Mapping[str, Any]) -> dict[str, Any]:
    """Return running check-accuracy score (rewards accuracy on checks, never volume)."""
    planted_seen = int(checks.get("planted_seen") or 0)
    planted_caught = int(checks.get("planted_caught") or 0)
    known_clean_seen = int(checks.get("known_clean_seen") or 0)
    false_alarms = int(checks.get("false_alarms") or 0)
    checks_total = planted_seen + known_clean_seen
    checks_correct = planted_caught + max(0, known_clean_seen - false_alarms)
    accuracy_pct = round((checks_correct * 100) / checks_total) if checks_total else None
    return {
        "checks_correct": checks_correct,
        "checks_total": checks_total,
        "accuracy_pct": accuracy_pct,
    }


def evaluate_single_check_answer(
    item: Mapping[str, Any],
    answer: str,
) -> dict[str, Any]:
    """Grade one already-submitted answer against a hidden check card (#14562 Item 2).

    Only call AFTER the helper's answer has been committed so future check cards
    never leak before they are answered.
    """
    kind = str(item.get("check_kind") or "").strip().lower()
    if kind not in ("planted", "known_clean"):
        return {"is_check": False}

    ans = str(answer or "").strip().lower()
    expected = str(item.get("expected_answer") or "").strip().lower()
    raw_expl = str(item.get("check_explanation") or "").strip()
    for prefix in ("Planted mistake:", "Known clean:"):
        if raw_expl.lower().startswith(prefix.lower()):
            raw_expl = raw_expl[len(prefix) :].strip()
            break
    if raw_expl:
        raw_expl = raw_expl[0].upper() + raw_expl[1:]

    if kind == "planted":
        caught_set = {
            str(a).strip().lower()
            for a in (item.get("accepted_catch_answers") or (() if not expected else (expected,)))
        }
        caught = ans in caught_set
        line = (
            f"You caught a planted mistake. Good eye. {raw_expl}".strip()
            if caught
            else f"This one had a planted mistake. {raw_expl}".strip()
        )
    else:
        alarm_set = {
            str(a).strip().lower()
            for a in (item.get("false_alarm_answers") or ())
        }
        caught = ans not in alarm_set
        line = (
            "This card was fine, and you kept it."
            if caught and ans == "keep"
            else "This card was fine."
        )

    return {
        "is_check": True,
        "check_kind": kind,
        "caught": caught,
        "expected_answer": expected or None,
        "line": line,
    }


def is_signed_in_grader(grader: str | None) -> bool:
    """Return True iff `grader` uses the signed-in account key ``user:<positive int>``."""
    cleaned = str(grader or "").strip()
    if not cleaned.startswith("user:"):
        return False
    suffix = cleaned[5:]
    return suffix.isdigit() and int(suffix) > 0


def compute_peer_agreement(
    grader: str,
    rows: Iterable[Mapping[str, Any]],
    *,
    excluded_keys: Iterable[str] = (),
) -> dict[str, Any]:
    """Compute how often `grader` matched signed-in peer accounts across overlapping cards.

    Call 120 (#12538 / #14529): the legacy labels saved under typed names stay
    untouched for completion/count reporting, while agreement between labelers
    is counted within signed-in ``user:<id>`` accounts only so one person under
    a legacy typed name and a signed-in account never counts as two peers agreeing.

    Expects deduplicated latest-per-(grader, item_key) dicts with keys
    ``grader``, ``item_key``, and ``grade`` (or ``answer``). Returns ``None``
    for ``peer_agreement_rate`` when ``peer_overlap_items == 0`` so callers
    never report a made-up percentage.
    """
    excluded = set(excluded_keys)
    grader_key = str(grader or "").strip()
    by_grader: dict[str, dict[str, str]] = {}
    for row in rows:
        g = str(row.get("grader") or "").strip()
        key = str(row.get("item_key") or "").strip()
        ans = str(row.get("grade") or row.get("answer") or "").strip().lower()
        if not g or not key or not ans or key in excluded:
            continue
        by_grader.setdefault(g, {})[key] = ans

    mine = by_grader.get(grader_key, {})
    if is_signed_in_grader(grader_key):
        others = {
            g: answers
            for g, answers in by_grader.items()
            if g != grader_key and is_signed_in_grader(g)
        }
    else:
        others = {}

    overlap = 0
    matched = 0
    for key, my_ans in mine.items():
        peer_answers = [answers[key] for answers in others.values() if key in answers]
        if not peer_answers:
            continue
        overlap += 1
        counts: dict[str, int] = {}
        for ans in peer_answers:
            counts[ans] = counts.get(ans, 0) + 1
        top_count = max(counts.values())
        tied_or_majority = {ans for ans, cnt in counts.items() if cnt == top_count}
        if my_ans in tied_or_majority:
            matched += 1

    return {
        "done_count": len(mine),
        "peer_overlap_items": overlap,
        "peer_matched_items": matched,
        "peer_agreement_rate": round(matched / overlap, 4) if overlap else None,
        "other_labeler_count": sum(1 for answers in others.values() if answers),
    }

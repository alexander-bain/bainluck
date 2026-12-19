"""Shared batch-mixing and reliability helpers for 506: A and 507: B (#11996).

Kept dependency-free (stdlib only) so both the unified labeling surface (506: A)
and the `/guess` find-the-mistake flow (507: B) use one deterministic mixing rule
and one set of catch-rate / false-alarm-rate / peer-agreement calculations.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable, Mapping, Sequence

_CHECK_SECRET_FIELDS: tuple[str, ...] = (
    "check_kind",
    "expected_answer",
    "accepted_catch_answers",
    "false_alarm_answers",
    "check_explanation",
    "_market_keys",
)


def fold_great_answer(answer: str | None) -> str:
    """Call 387 Rule 4: fold ``great`` to ``keep`` for shared readers."""
    norm = str(answer or "").strip().lower()
    if norm == "great":
        return "keep"
    return norm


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


MIN_MARKET_REPEAT_DISTANCE = 13
_STRUCTURED_MARKET_ITEM_KEY_RE = re.compile(
    r"^(?:outside:)?(?:claim|triage|compare|futures|market):(\d+)(?:$|:)"
)
_BUNDLE_MARKET_IDS_RE = re.compile(r"^bundle:(?:[^:]+:)+([0-9][0-9-]*|-[0-9-]+)$")
_EVENT_ITEM_KEY_RE = re.compile(r"^(?:outside:)?event:(\d+)(?:$|:)")


def parse_positive_int_id(raw: Any) -> int | None:
    """Return a positive integer ID or None if empty, bool, or non-numeric."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, str):
        text = raw.strip()
        if not text.isdigit():
            return None
        val = int(text)
        return val if val > 0 else None
    return None


def extract_bundle_key_market_ids(item_key: str) -> set[str]:
    """Extract valid ``mid:<id>`` tokens from a structured bundle item key."""
    m_bundle = _BUNDLE_MARKET_IDS_RE.match(item_key.strip())
    if not m_bundle:
        return set()
    keys: set[str] = set()
    for mid_str in m_bundle.group(1).split("-"):
        parsed = parse_positive_int_id(mid_str)
        if parsed is not None:
            keys.add(f"mid:{parsed}")
    return keys


def extract_item_market_keys(item: Mapping[str, Any]) -> set[str]:
    """Return normalized market identity tokens referenced by one labeling item."""
    keys: set[str] = set()

    def _walk(node: Any, parent_key: str = "") -> None:
        if isinstance(node, Mapping):
            for k, v in node.items():
                if k in ("market_id", "source_market_id", "original_market_id") and v is not None:
                    if not isinstance(v, bool):
                        text = str(v).strip()
                        if text:
                            keys.add(f"mid:{text}")
                elif k in ("market_ids", "member_ids") and isinstance(v, (list, tuple)):
                    for mid in v:
                        parsed = parse_positive_int_id(mid)
                        if parsed is not None:
                            keys.add(f"mid:{parsed}")
                elif k == "id" and parent_key == "data" and v is not None:
                    parsed = parse_positive_int_id(v)
                    if parsed is not None:
                        if str(node.get("type") or "").strip().lower() == "event":
                            keys.add(f"event:{parsed}")
                        else:
                            keys.add(f"mid:{parsed}")
                else:
                    _walk(v, str(k))
        elif isinstance(node, (list, tuple)):
            for elem in node:
                _walk(elem, parent_key)

    _walk(item)
    for raw_key in item.get("_market_keys") or ():
        if raw_key:
            keys.add(str(raw_key))

    item_key = str(item.get("item_key") or "").strip()
    if item_key:
        if item_key.startswith("rodeo:srv-"):
            srv_id = item_key[len("rodeo:srv-") :].split(":", 1)[0]
            if srv_id:
                keys.add(f"rodeo_srv:{srv_id}")
        else:
            # Always merge valid member IDs from a structured roundup key even when
            # another member already populated ``keys`` (Checker #14562).
            keys.update(extract_bundle_key_market_ids(item_key))
            if not any(k.startswith(("mid:", "rodeo_srv:", "event:")) for k in keys):
                m_key = _STRUCTURED_MARKET_ITEM_KEY_RE.match(item_key)
                if m_key:
                    keys.add(f"mid:{m_key.group(1)}")
                else:
                    m_ev = _EVENT_ITEM_KEY_RE.match(item_key)
                    if m_ev:
                        keys.add(f"event:{m_ev.group(1)}")

    card = item.get("card")
    if isinstance(card, Mapping) and not keys:
        title = " ".join(str(card.get("title") or "").split()).strip().lower()
        if len(title) >= 12:
            keys.add(f"title:{title}")

    return keys


def find_market_repeat_conflicts(
    items: Sequence[Mapping[str, Any]],
    *,
    min_distance: int = MIN_MARKET_REPEAT_DISTANCE,
) -> list[tuple[int, int, str]]:
    """Return ``(i, j, key)`` pairs where two items share a market within ``min_distance`` slots."""
    if min_distance <= 1 or len(items) <= 1:
        return []
    key_sets = [extract_item_market_keys(it) for it in items]
    conflicts: list[tuple[int, int, str]] = []
    for i in range(len(items)):
        ki = key_sets[i]
        if not ki:
            continue
        upper = min(len(items), i + min_distance)
        for j in range(i + 1, upper):
            overlap = sorted(ki & key_sets[j])
            if overlap:
                conflicts.append((i, j, overlap[0]))
    return conflicts


def _slot_conflicts(
    key_sets: Sequence[set[str]],
    candidate_keys: set[str],
    slot: int,
    *,
    min_distance: int,
    skip_index: int | None = None,
) -> bool:
    if not candidate_keys:
        return False
    lo = max(0, slot - (min_distance - 1))
    hi = min(len(key_sets), slot + min_distance)
    for idx in range(lo, hi):
        if idx == slot or idx == skip_index:
            continue
        if candidate_keys & key_sets[idx]:
            return True
    return False


def separate_market_repeats(
    items: Sequence[Mapping[str, Any]],
    *,
    min_distance: int = MIN_MARKET_REPEAT_DISTANCE,
    keep_first_fixed: bool = True,
    prefix_items: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Deterministically swap items so no shared market appears within ``min_distance`` slots.

    When ``prefix_items`` (ordered oldest -> newest completed items ahead of ``items``)
    is given, items within ``min_distance - 1`` slots of the tail of ``prefix_items``
    are also spaced away or dropped rather than served back-to-back across a resume.
    When a conflicting card cannot be placed at least ``min_distance`` slots away
    from an earlier card on the same market (such as a thin pool), the later card
    is dropped rather than served as a repeat.
    """
    out = [dict(it) for it in items]
    if min_distance <= 1 or not out or (len(out) <= 1 and not prefix_items):
        return out
    prefix_tail = list(prefix_items)[-(min_distance - 1) :] if prefix_items else []
    prefix_key_sets = [extract_item_market_keys(it) for it in prefix_tail]
    prefix_len = len(prefix_key_sets)
    key_sets = [extract_item_market_keys(it) for it in out]
    combined_keys = [*prefix_key_sets, *key_sets]
    start_idx = 1 if keep_first_fixed else 0

    i = 0 if prefix_len else start_idx
    while i < len(out):
        ki = key_sets[i]
        slot_idx = prefix_len + i
        if not ki or not any(
            ki & combined_keys[prev]
            for prev in range(max(0, slot_idx - (min_distance - 1)), slot_idx)
        ):
            i += 1
            continue
        n = len(out)
        swap_floor = 0 if i == 0 else start_idx
        # Search nearest valid swap partner (first forward, then any distance).
        best_j: int | None = None
        for offset in range(1, n):
            for j in (i + offset, i - offset):
                if j < swap_floor or j >= n or j == i:
                    continue
                kj = key_sets[j]
                if abs(i - j) < min_distance and (ki & kj):
                    continue
                if not _slot_conflicts(
                    combined_keys, ki, prefix_len + j, min_distance=min_distance, skip_index=slot_idx
                ) and not _slot_conflicts(
                    combined_keys, kj, slot_idx, min_distance=min_distance, skip_index=prefix_len + j
                ):
                    best_j = j
                    break
            if best_j is not None:
                break
        if best_j is not None:
            out[i], out[best_j] = out[best_j], out[i]
            key_sets[i], key_sets[best_j] = key_sets[best_j], key_sets[i]
            combined_keys[slot_idx], combined_keys[prefix_len + best_j] = (
                combined_keys[prefix_len + best_j],
                combined_keys[slot_idx],
            )
            i += 1
        else:
            out.pop(i)
            key_sets.pop(i)
            combined_keys.pop(slot_idx)
    return out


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
        ans = fold_great_answer(raw_ans)
        kind = str(spec.get("check_kind") or "").strip().lower()
        expected = fold_great_answer(spec.get("expected_answer"))
        if expected:
            known_total += 1
            if ans == expected:
                known_exact_matches += 1

        if kind == "planted":
            planted_seen += 1
            caught_set = {
                fold_great_answer(a)
                for a in (spec.get("accepted_catch_answers") or (() if not expected else (expected,)))
            }
            if ans in caught_set:
                planted_caught += 1
        elif kind == "known_clean":
            known_clean_seen += 1
            alarm_set = {
                fold_great_answer(a)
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

    ans = fold_great_answer(answer)
    expected = fold_great_answer(item.get("expected_answer"))
    raw_expl = str(item.get("check_explanation") or "").strip()
    for prefix in ("Planted mistake:", "Known clean:"):
        if raw_expl.lower().startswith(prefix.lower()):
            raw_expl = raw_expl[len(prefix) :].strip()
            break
    if raw_expl:
        raw_expl = raw_expl[0].upper() + raw_expl[1:]

    if kind == "planted":
        caught_set = {
            fold_great_answer(a)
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
            fold_great_answer(a)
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
        ans = fold_great_answer(row.get("grade") or row.get("answer"))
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

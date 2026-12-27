"""Admission for retrospective single-market training, with no warehouse writes.

The resolver in reconcile.py can propose an atom by title, or substitute a
catalog title for a missing display record. Neither proves what was shown.
Require frozen wording and independently bound identities for both sides of a
preference. A missing proof costs coverage rather than weakening admission.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from .reconcile import decode_grade
from .schema import sha256_text

if TYPE_CHECKING:
    from .single_engine import MarketItem

Judgment = tuple[dict[str, Any], list[str], list[str]]
_ORDINAL = {"great": 2, "keep": 1, "dull": 0, "fix": None, "drop": None}
_MALFORMED = (
    KeyError,
    TypeError,
    ValueError,
    AttributeError,
    OverflowError,
    RecursionError,
)
# These imports in reconcile.py construct shown_text from hist["key_to_title"].
_RECONSTRUCTED = {
    "practice_round1",
    "practice_round2",
    "practice_852_ideas",
    "practice_852_new_picks",
}


class _Reject(Exception):
    """Only constant, aggregate-safe reason codes are allowed."""


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("Timestamp requires a timezone")
    return dt.astimezone(UTC)


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Ambiguous display record")
    return obj


def _check_atom(item: MarketItem, atom_id: str, snapshot: str, at: datetime) -> None:
    if item.snapshot_id != snapshot or _utc(item.snapshot_exported_at) > at:
        raise _Reject("mismatched_or_future_snapshot")
    if item.resolution_date and at >= _utc(item.resolution_date):
        raise _Reject("already_resolved")
    if not (
        item.atom_id == atom_id
        and item.atom_kind in ("binary_market", "field_market")
        and item.book_valid == item.taste_valid == 1
        and item.event_linked == 0
        and item.is_sealed_eval == 0
        and type(item.cv_fold) is int
        and 0 <= item.cv_fold < 5
        and _text(item.story_cluster_id)
        and _text(item.source)
        and _text(item.external_id)
        and _text(item.raw_title)
    ):
        raise _Reject("ineligible_atom")


def _matches(key: str, atom: MarketItem) -> bool:
    if key in (atom.atom_id, f"fun:{atom.source}:{atom.external_id}"):
        return True
    mid = atom.market_id
    return type(mid) is int and key in (f"market:{mid}", f"futures:{mid}")


def _matches_pair(
    row: dict[str, Any], shown: dict[str, Any], left: MarketItem, right: MarketItem
) -> bool:
    """A title-only reverse lookup cannot establish original left/right roles."""
    if (
        shown.get("kind") != "market"
        or row.get("shown_wording_style") not in (None, "market")
        or shown.get("left") != [left.raw_title]
        or shown.get("right") != [right.raw_title]
        or left.raw_title == right.raw_title
        or (left.source, left.external_id) == (right.source, right.external_id)
        or (
            left.twin_equivalence_id
            and left.twin_equivalence_id == right.twin_equivalence_id
        )
        or row.get("ordinal_target") is not None
        or shown.get("repeat_of") is not None
        or shown.get("comparison_omit") is not None
        or shown.get("omitted_member_key") is not None
    ):
        return False
    for side, atom in (("left_keys", left), ("right_keys", right)):
        keys = shown.get(side)
        if not isinstance(keys, list) or len(keys) != 1 or not _matches(keys[0], atom):
            return False

    # Source 5 reads the DB button code. An inbox export's answer is already
    # decoded. In particular "neither" is ambiguous without its provenance.
    encoding = shown.get("grade_encoding")
    if row["population_regime"] == "comparisons_861_market":
        if encoding not in (None, "raw_db"):
            return False
        encoding = "raw_db"
    if encoding == "raw_db":
        answer = decode_grade("label_fun_choice", row["raw_grade"])
    elif encoding == "canonical":
        answer = row["raw_grade"]
    else:
        return False
    return (
        answer in ("left", "right", "both", "neither")
        and answer == row["canonical_grade"]
    )


def _admit(
    entry: Judgment, atoms: Mapping[str, MarketItem], assigned_uids: set[str] | None
) -> datetime:
    row, left, right = entry
    refit = assigned_uids is not None
    if refit:
        if (
            row["judgment_uid"] not in assigned_uids
            or row["source_file"] != "prospective"
            or row["population_regime"] not in ("prospective_v1_1", "prospective_v1_3")
            or row["surface"] not in ("label_triage", "label_private_draft")
            or row["judgment_type"] != "ordinal_5"
        ):
            raise _Reject("unverified_refit")
    elif (
        row["source_file"] == "prospective"
        or row["population_regime"].startswith("prospective_")
        or (row["judgment_type"], row["surface"])
        not in (("ordinal_5", "label_triage"), ("pairwise_pref", "label_fun_choice"))
    ):
        raise _Reject("ineligible_source")
    if (
        type(row["is_founder"]) is not int
        or row["is_founder"] != 1
        or row["is_sealed_eval"] != 0
        or row["is_repeat_swap"] != 0
        or row["retrospective_cv_only"] != int(not refit)
        or row["target_kind"] != "single_atom"
    ):
        raise _Reject("ineligible_judgment")
    required = (
        "grader_id",
        "judgment_uid",
        "as_of_snapshot_id",
        "item_key",
        "slate_id",
        "population_regime",
        "source_file",
        "raw_grade",
    )
    if not all(_text(row[k]) for k in required):
        raise _Reject("missing_metadata")
    pair = row["judgment_type"] == "pairwise_pref"
    slate = row["slate_id"].casefold().replace("_", "-")
    if (
        row["grader_id"].casefold() in ("unknown", "grader:unknown")
        or slate.startswith(("label-claim", "label-outside-test"))
        or row["item_key"].casefold().startswith("claim:")
        or row["population_regime"] == "claim_truth_excluded"
        or (slate.startswith("label-fun-choice") and not pair)
    ):
        raise _Reject("ineligible_source")
    if row["population_regime"] in _RECONSTRUCTED or not row.get("shown_text_json"):
        raise _Reject("missing_frozen_wording")
    # Recheck the original arrays: the historical parser drops nulls and
    # converts malformed JSON to an empty list, obscuring missing roles.
    rhs = row.get("right_atom_ids_json")
    if (
        len(left) != 1
        or len(right) != int(pair)
        or not all(_text(aid) and aid in atoms for aid in left + right)
        or json.loads(row["atom_ids_json"]) != left
        or (json.loads(rhs) if rhs is not None else []) != right
    ):
        raise _Reject("unresolved_atoms")

    weight = row["sample_weight"]
    propensity = row.get("sampling_propensity")
    if (
        not math.isfinite(weight)
        or weight <= 0
        or (propensity is not None and not 0 < propensity <= 1)
    ):
        raise _Reject("invalid_weight")
    at = _utc(row["graded_at"])
    for aid in left + right:
        _check_atom(atoms[aid], aid, row["as_of_snapshot_id"], at)

    # Retain the legacy reserved split for the historical inbox batches only.
    # No catalog atom is removed just because it cannot supply a training grade.
    legacy_slate = slate.startswith(
        ("label-guess-ideas-v1-", "label-exceptional-picks-", "label-fun-choice-")
    ) or slate in (
        "label-fun-or-not-v1",
        "label-fun-pairs-v1",
        "label-fun-or-not-v2",
        "label-fun-or-not-second-look-v1",
        "label-exceptional-baseline-v1",
    )
    if legacy_slate and any(
        sha256_text(f"fun:{atoms[aid].source}:{atoms[aid].external_id}")[0] in "0123"
        for aid in left + right
    ):
        raise _Reject("legacy_reserved")

    first = atoms[left[0]]
    if (row["story_cluster_id"], row["cv_fold"]) != (
        first.story_cluster_id,
        first.cv_fold,
    ):
        raise _Reject("split_mismatch")
    if row.get("market_ids_json") is not None:
        mids = json.loads(row["market_ids_json"])
        if (
            not isinstance(mids, list)
            or not all(type(mid) is int for mid in mids)
            or mids != [atoms[aid].market_id for aid in left + right]
        ):
            raise _Reject("market_id_mismatch")

    shown = json.loads(row["shown_text_json"], object_pairs_hook=_unique_keys)
    if not isinstance(shown, dict):
        raise _Reject("missing_frozen_wording")
    if pair:
        if not _matches_pair(row, shown, first, atoms[right[0]]):
            raise _Reject("unverified_comparison")
        return at

    if refit:
        if (
            row["item_key"] != first.atom_id
            or shown.get("prompt") != first.raw_title
            or set(shown) - {"prompt", "context_line", "face"}
            or (
                "face" in shown
                and (
                    not isinstance(shown["face"], dict)
                    or shown["face"].get("prompt_text") != shown.get("prompt")
                )
            )
        ):
            raise _Reject("unverified_refit")
    elif (
        not _matches(row["item_key"], first)
        or shown.get("title") != first.raw_title
        or set(shown) - {"title", "note"}
    ):
        raise _Reject("unverified_single")
    grade = decode_grade("label_triage", row["raw_grade"])
    if grade != row["canonical_grade"] or row["ordinal_target"] != _ORDINAL[grade]:
        raise _Reject("inconsistent_grade")
    return at


def eligible_judgments(
    rows: Iterable[Judgment],
    atom_map: Mapping[str, MarketItem],
    *,
    grader_id: str | None = None,
    rejection_counts: Counter[str] | None = None,
) -> list[Judgment]:
    """Return one valid judgment per target for a single, exact grader ID.

    Never assume multiple founder aliases identify one person. Select one
    privately via grader_id when several have admissible evidence. Replayed
    saves count once. A card corrected with Back counts with its newest grade.
    Other disagreeing copies and ambiguous assignments are removed.
    The preference for a winner is invariant under swapping both sides.
    """
    if grader_id is not None and not _text(grader_id):
        raise ValueError("Specify a nonempty grader_id")
    return _select(rows, atom_map, grader_id, rejection_counts, None)


def eligible_refit_judgments(
    rows: Iterable[Judgment],
    atom_map: Mapping[str, MarketItem],
    *,
    grader_id: str,
    assigned_uids: set[str],
    rejection_counts: Counter[str] | None = None,
) -> list[Judgment]:
    """Fit-only singles released by prospective.completed_for_refit after evaluation.

    Never use this path for historical model selection or estimating lift.
    """
    if not _text(grader_id) or not isinstance(assigned_uids, set):
        raise ValueError("Specify an exact grader_id and verified assignment UIDs")
    return _select(rows, atom_map, grader_id, rejection_counts, assigned_uids)


def _prior_saves(rows: list[Judgment]) -> dict[int, str]:
    """Identify superseded saves before testing the latest save for eligibility.

    In an ordinary set a correction is a second save by the same person of the
    same card in the same set (#16314). The newest save is the grade, as on the
    server. It replaces the older ones even when it fails a check below. The card
    then sits out, because its old grade is a known mistake.

    In A → B → A, both earlier decisions were replaced. Repeating the
    same grade without a change still uses the first eligible copy.
    """
    saves = defaultdict(list)
    for i, entry in enumerate(rows):
        try:
            row = entry[0]
            if row["judgment_type"] != "ordinal_5":
                continue
            card = (row["grader_id"], row["slate_id"], row["item_key"])
            save = (_utc(row["graded_at"]), row["canonical_grade"], i)
            saves[card].append(save)
        except _MALFORMED:
            continue  # Turned away below.
    prior: dict[int, str] = {}
    for group in saves.values():
        if len(group) == 1:
            continue
        latest, final_grade, _ = max(group, key=lambda save: save[0])
        last_other = max(
            (at for at, grade, _ in group if grade != final_grade), default=None
        )
        if last_other is None:
            continue  # No correction. Apply the usual duplicate checks.
        if last_other == latest:
            prior.update((i, "conflict") for _, _, i in group)
            continue
        for at, _, i in group:
            if at < latest:
                prior[i] = "replaced" if at <= last_other else "duplicate"
    return prior


def _select(
    rows: Iterable[Judgment],
    atom_map: Mapping[str, MarketItem],
    grader_id: str | None,
    rejection_counts: Counter[str] | None,
    assigned_uids: set[str] | None,
) -> list[Judgment]:
    rejected = rejection_counts if rejection_counts is not None else Counter()
    rows = list(rows)
    prior = _prior_saves(rows) if assigned_uids is None else {}
    valid = []
    graders: set[str] = set()
    for i, entry in enumerate(rows):
        try:
            row, left, right = entry
            if grader_id is not None and row.get("grader_id") != grader_id:
                raise _Reject("other_grader")
            if i in prior:
                raise _Reject(prior[i])
            at = _admit(entry, atom_map, assigned_uids)
        except _Reject as exc:
            rejected[str(exc)] += 1
            continue
        except _MALFORMED:
            rejected["malformed"] += 1
            continue
        graders.add(row["grader_id"])
        target = tuple(sorted(left + right))
        grade = row["canonical_grade"]
        outcome = (
            ("winner", left[0] if grade == "left" else right[0])
            if grade in ("left", "right")
            else ("grade", grade)
        )
        valid.append((at, row["judgment_uid"], target, outcome, entry))
    if len(graders) > 1:
        raise ValueError(
            "Multiple founder IDs. Pass grader_id to select one exact identity."
        )

    assignments = defaultdict(set)
    outcomes = defaultdict(set)
    identities = defaultdict(set)
    for _, uid, target, outcome, (row, left, right) in valid:
        assignment = (row["slate_id"], row["item_key"])
        identities[uid].add(assignment)
        assignments[assignment].add(tuple(left + right))
        outcomes[target].add(outcome)

    first: dict[tuple[str, ...], Judgment] = {}
    for _, uid, target, _, entry in sorted(valid, key=lambda v: v[:2]):
        row = entry[0]
        if (
            len(identities[uid]) != 1
            or len(assignments[row["slate_id"], row["item_key"]]) != 1
            or len(outcomes[target]) != 1
        ):
            rejected["conflict"] += 1
        elif target in first:
            rejected["duplicate"] += 1
        else:
            first[target] = entry
    return list(first.values())

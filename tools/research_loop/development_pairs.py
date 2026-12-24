"""Read-only comparison on assignment-verified development pairs.

Supply complete component metadata (held aliases included), exact single-atom
records and independently retained pre-offer pins. A receipt binds the visible
face, verified history, both original members and frozen E1/E2 forecasts. The
caller verifies their training cutoff and source completeness. Never reconstruct
a missing receipt from a grade. Results are conditional development diagnostics.
"""

from dataclasses import asdict, dataclass

from . import grade_checks as checks
from . import residual_synergy as rs
from .eval_harness import _stratified_discordance
from .schema import sha256_json


@dataclass(frozen=True)
class Offer:
    uid: str
    pair: rs.Pair
    previous_e2: float
    display_hash: str
    grader: str
    snapshot: str
    slate: str
    item: str
    frozen: str
    offered: str
    exposure_clear: bool

    def digest(self):
        return sha256_json(asdict(self))


def _read(row, offer, pin, atoms, grader):
    import json

    p = offer.pair
    keys = [p.a.key, p.b.key]
    display = json.loads(row["shown_text_json"], object_pairs_hook=checks._unique_keys)
    when = checks._utc(row["graded_at"])
    if not (
        pin == offer.digest()
        and offer.uid == row["judgment_uid"]
        and checks._text(offer.uid)
        and offer.exposure_clear is True
        and offer.grader == grader == row["grader_id"]
        and row["is_founder"] == 1
        and row["is_sealed_eval"] == row["is_repeat_swap"] == 0
        and row["surface"] == "label_private_draft"
        and row["target_kind"] == "combination"
        and row["judgment_type"] == "ordinal_5"
        and row["slate_id"] == offer.slate
        and row["item_key"] == offer.item
        and all(checks._text(k) for k in (offer.item, offer.slate, offer.snapshot))
        and not offer.slate.lower().replace("_", "-").startswith("label-claim")
        and not offer.item.lower().startswith("claim:")
        and offer.snapshot == row["as_of_snapshot_id"]
        and checks._utc(offer.frozen) < checks._utc(offer.offered) <= when
        and type(offer.previous_e2) in (int, float)
        and 0 <= offer.previous_e2 <= 1
        and isinstance(display, dict)
        and checks._text(display.get("prompt"))
        and set(display) <= {"prompt", "member_titles", "context_line", "face"}
        and isinstance(display.get("member_titles"), list)
        and len(display["member_titles"]) == 2
        and all(map(checks._text, display["member_titles"]))
        and len({t.casefold() for t in display["member_titles"]}) == 2
        and (
            "face" not in display
            or (
                isinstance(display["face"], dict)
                and display["face"].get("prompt_text") == display["prompt"]
            )
        )
        and sha256_json(display) == offer.display_hash
        and keys == json.loads(row["atom_ids_json"])
        and (
            row["right_atom_ids_json"] is None
            or json.loads(row["right_atom_ids_json"]) == []
        )
        and len(set(keys)) == 2
    ):
        raise ValueError("unverified offer")
    for leg in (p.a, p.b):
        atom = atoms[leg.key]
        checks._check_atom(atom, leg.key, offer.snapshot, when)
        if (
            atom.story_cluster_id != leg.story
            or atom.p_market != leg.probability
            or checks._utc(atom.snapshot_exported_at) > checks._utc(offer.frozen)
        ):
            raise ValueError("changed member")
    grade = checks.decode_grade(row["surface"], row["raw_grade"])
    if (
        grade != row["canonical_grade"]
        or row["ordinal_target"] != checks._ORDINAL[grade]
    ):
        raise ValueError("inconsistent grade")
    rs.design(p)
    return grade


def _slice(rows, folds, scores, labels, subset):
    cells = [[j for j in subset if folds[j] == f] for f in range(5)]
    keys = [r.pair.key for r in rows]
    y = [r.great for r in rows]
    usable = sum(0 < sum(y[j] for j in c) < len(c) for c in cells)
    short = sum(max(0, 20 - len(c)) for c in cells)
    report = {
        "pairs": len(subset),
        "comparable_folds": usable,
        "missing_comparable_folds": 5 - usable,
        "top20_folds": sum(len(c) >= 20 for c in cells),
        "missing_slots": short,
        "status": "UNDERPOWERED" if short or usable < 5 else "UNPROVEN",
        "methods": {},
        "discordance": {},
    }
    if not scores:
        return report
    lists = {}
    for name, pred in scores.items():
        auc, great, _ = rs._within_folds(cells, y, pred, keys, 20)
        counts = {
            g: rs._within_folds(cells, [v == g for v in labels], pred, keys, 20)[1]
            for g in ("keep", "dull")
        }
        report["methods"][name] = {"auc": auc, "great": great, **counts}
        lists[name] = [
            {keys[j] for j in sorted(c, key=lambda j: (-pred[j], keys[j]))[:20]}
            for c in cells
        ]
    if not short:
        positives = {k for k, hit in zip(keys, y, strict=True) if hit}
        for name in ("stronger", "previous"):
            test = _stratified_discordance(
                list(zip(lists["residual"], lists[name], strict=True)), positives
            )
            report["discordance"][name] = test if test["discordant_a"] else None
    return report


def benchmark(conn, *, grader, atoms, catalog, offers, pins):
    """Offer and pin tables keyed by original judgment UID. No pooled ranks.

    Accept only independent pair slots for the exact test. Keep, Dull and
    Great are separate. Fix and Drop never count as plain Keep or Dull.
    """
    import json

    if not checks._text(grader) or grader.casefold() in ("unknown", "grader:unknown"):
        raise ValueError("exact grader required")
    # Start from the independently pinned offer universe. A missing response
    # is not an exposure exemption, a rejection or a short ranking.
    entries, roots = rs.components(catalog)
    held = {roots[k] for k, v in entries.items() if v.reserved}
    expected = {
        uid: o
        for uid, o in offers.items()
        if o.grader == grader
        and o.uid == uid
        and pins.get(uid) == o.digest()
        and all(
            k in roots
            and roots[k] not in held
            and k in atoms
            and atoms[k].is_sealed_eval == 0
            for k in o.pair.key
        )
    }
    saved = set()
    singles = []
    candidates = []
    rejected = 0
    for result in conn.execute(
        """SELECT * FROM unified_judgments
            WHERE is_sealed_eval=0 AND grader_id=? AND judgment_type='ordinal_5'
            AND target_kind IN ('single_atom','combination') ORDER BY judgment_uid""",
        (grader,),
    ):
        row = dict(result)
        if row["target_kind"] == "single_atom":
            singles.append((row, json.loads(row["atom_ids_json"]), []))
            continue
        uid = row["judgment_uid"]
        saved.add(uid)
        try:
            offer = offers[uid]
            grade = _read(row, offer, pins[uid], atoms, grader)
        except (KeyError, TypeError, ValueError, checks._Reject):
            rejected += 1
            continue
        candidates.append((offer, grade))
    parts = {
        left[0]: r["canonical_grade"]
        for r, left, _ in checks.eligible_judgments(singles, atoms, grader_id=grader)
    }
    candidates.sort(key=lambda x: x[0].pair.key)
    rows = [rs.Judgment(o.pair, g == "great", grader) for o, g in candidates]
    labels = [g for _, g in candidates]
    occupied = set(held)
    assignments = set()
    ordinary = []
    missing_parts = 0
    for i, (o, _) in enumerate(candidates):
        members = {roots[k] for k in o.pair.key}
        if (
            members & occupied
            or (o.slate, o.item) in assignments
            or any(entries[a.key] != a for a in (o.pair.a, o.pair.b))
        ):
            raise ValueError("held, changed or repeated component")
        assignments.add((o.slate, o.item))
        occupied.update(members)
        grades = [parts.get(k) for k in o.pair.key]
        missing_parts += grades.count(None)
        if all(g in ("keep", "dull") for g in grades):
            ordinary.append(i)
    scores = {}
    folds = list(range(len(rows)))
    if len(rows) >= 5:
        _, folds = rs.partition(rows, catalog)
        training = [[r for j, r in enumerate(rows) if folds[j] != f] for f in range(5)]
        if all(len({r.great for r in train}) == 2 for train in training):
            models = [rs.fit(train) for train in training]
            scores = {
                "stronger": [max(r.pair.a.e1, r.pair.b.e1) for r in rows],
                "previous": [o.previous_e2 for o, _ in candidates],
                "residual": [
                    models[f].scores(r.pair)[1]
                    for f, r in zip(folds, rows, strict=True)
                ],
            }
    verified = {o.uid for o, _ in candidates}
    if verified - expected.keys():
        raise ValueError("unbound whole response")

    def coverage(ids):
        missing = len(ids - saved)
        denied = len((ids & saved) - verified)
        return {
            "offered": len(ids),
            "verified": len(ids & verified),
            "missing": missing,
            "rejected": denied,
            "conditional": bool(missing or denied),
        }

    whole = coverage(set(expected))
    ordinary_ids = {
        uid
        for uid, o in expected.items()
        if all(parts.get(k) in ("keep", "dull") for k in o.pair.key)
    }
    return {
        "whole": whole,
        "outside_pinned_offers": len(saved - expected.keys()),
        "unverified": rejected,
        "missing_part_grades": missing_parts,
        "overall": {
            **_slice(rows, folds, scores, labels, range(len(rows))),
            "whole": whole,
        },
        "ordinary": {
            **_slice(rows, folds, scores, labels, ordinary),
            "whole": coverage(ordinary_ids),
        },
    }

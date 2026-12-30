#!/usr/bin/env python3
"""#12095 Decide 37-B: score one ranking slate against the family's grades.

    python3 tools/ranking/scorecard.py --slate evals/ranking/slates/<file>.json
        [--previous <yesterday's slate>.json | --slates-dir evals/ranking/slates]
        [--grades-dir evals/ranking/grades] [--replay movement | --replay pkg.mod:fn]

A slate is the JSON ``GET /api/admin/ranking/slates/{ref}`` returns (fetch it
with ``tools/ranking/grades.py fetch``). Grades are the files under
``evals/ranking/grades/`` whose ``slate_id`` matches.

Metrics, all over the top ten:

* **NDCG@10** against founder grades (shareable=2, interesting=1, neither=0;
  several founders average). No grades → UNKNOWN, never 0. A card with no grade
  counts 0 and the line says how many of the ten are ungraded — a partial
  score, which can sit above or below the full one — and with more than three
  ungraded it is UNKNOWN. Non-expert (kid) grades get their own line and never
  mix into the founder number. A grades file must say ``"expert": true|false``.
* **category entropy** (bits; the ceiling for ten cards is log2(10) ≈ 3.32).
* **max entity repeats** — the most cards sharing one team/person/outcome.
* **sameness** — how many of today's ten were in the previous day's served ten
  for the same surface. No previous slate → UNKNOWN.
* **freshness** — median age of the latest price, and the share that moved at
  least one point in 24h (over the cards where each is known).
* **truth-gate failures** — settled cards shown WITHOUT their result, stale and
  blend-missing cards (target 0). A finished game shown with its final score is
  a legitimate seat and is counted separately for information. Only a recorded
  ``True`` counts; an unknown flag is reported as unknown, never as a pass.

``--replay`` re-ranks the slate's stored candidate pool with another ranker and
prints its scorecard beside the served one, so a new ranking is scored against
last week's grades before it ships. A ranker is a function
``rank(candidates: list[dict]) -> list`` returning candidates (or their
``item_key``s) best first; built-ins: ``served``, ``movement``, ``closest``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import statistics
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

TOP = 10
GAINS = {"shareable": 2, "interesting": 1, "neither": 0}
#: A card "moved" in 24h at a change of at least one probability point.
MOVED_24H_MIN = 0.01
UNKNOWN = "UNKNOWN"
REPO = Path(__file__).resolve().parents[2]
if not __package__ and str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tools.ranking import arena

DEFAULT_GRADES_DIR = REPO / "evals" / "ranking" / "grades"
FIXED_CASES_PATH = REPO / "evals" / "ranking" / "fixed_cases.json"


# ── inputs ──────────────────────────────────────────────────────────────────


def load_json(path: Path) -> Any:
    return json.loads(Path(path).read_text())


def _stamp(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def normalize_grade(value: Any) -> Optional[str]:
    """A grade as stored: trimmed and lower-cased; None for a blank one."""
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


def grade_problems(doc: dict) -> list[str]:
    """Why a grades document cannot be scored (empty list = fine). ``expert``
    must be an explicit bool: a file without it never counts as a founder."""
    if arena.contains_turn(doc):
        return ["Arena preferences cannot be scored as single-card grades"]
    problems = []
    if not isinstance(doc.get("expert"), bool):
        problems.append("`expert` must be true or false")
    for item in doc.get("items") or ():
        grade = normalize_grade(item.get("grade"))
        if grade is not None and grade not in GAINS:
            problems.append(f"position {item.get('position')}: grade {item.get('grade')!r} is not one of {sorted(GAINS)}")
    return problems


def load_grades(grades_dir: Path, slate_id: str) -> list[dict]:
    """Every valid grade file under ``grades_dir`` for this slate, grades
    normalized. A file with a problem is skipped with a warning on stderr."""
    out = []
    if not grades_dir or not Path(grades_dir).is_dir():
        return out
    for path in sorted(Path(grades_dir).glob("*.json")):
        try:
            doc = load_json(path)
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict) or doc.get("slate_id") != slate_id or arena.contains_turn(doc):
            continue
        problems = grade_problems(doc)
        if problems:
            sys.stderr.write(f"skipping {path}: {'; '.join(problems)}\n")
            continue
        items = [{**i, "grade": normalize_grade(i.get("grade"))} for i in doc.get("items") or ()]
        out.append({**doc, "items": items})
    return out


def find_previous(slates_dir: Path, slate: dict) -> Optional[dict]:
    """The latest slate for the same surface captured 12–36 h before this one."""
    at = _stamp(slate.get("captured_at"))
    if at is None or not slates_dir or not Path(slates_dir).is_dir():
        return None
    best = None
    for path in Path(slates_dir).glob("*.json"):
        try:
            doc = load_json(path)
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict) or doc.get("surface") != slate.get("surface"):
            continue
        other = _stamp(doc.get("captured_at"))
        if other is None or not (at - timedelta(hours=36) <= other <= at - timedelta(hours=12)):
            continue
        if best is None or other > _stamp(best["captured_at"]):
            best = doc
    return best


def item_gains(grade_docs: Iterable[dict], *, expert: bool) -> dict[str, float]:
    """item_key → mean gain across the graders of one kind (founder or kid)."""
    per_item: dict[str, list[int]] = {}
    for doc in grade_docs:
        if doc.get("expert") is not expert or arena.contains_turn(doc):
            continue
        for item in doc.get("items") or ():
            grade = normalize_grade(item.get("grade"))
            if item.get("item_key") and grade in GAINS:
                per_item.setdefault(item["item_key"], []).append(GAINS[grade])
    return {key: sum(v) / len(v) for key, v in per_item.items()}


# ── metrics ─────────────────────────────────────────────────────────────────


#: More ungraded cards than this in the top ten and NDCG is UNKNOWN: an
#: ungraded card counts 0, which can understate OR overstate the score (one
#: graded card alone can read 1.000), so a mostly-ungraded ten says nothing.
MAX_UNGRADED = 3


def ndcg_at(ranking: list[str], gains: dict[str, float], k: int = TOP) -> dict:
    """``{"value", "graded", "ungraded", "reason"}``; value is None (UNKNOWN)
    with no grades, more than :data:`MAX_UNGRADED` ungraded cards in the top k,
    or an ideal gain of 0. Ungraded cards count 0 (partial, not a bound)."""
    top = ranking[:k]
    graded = sum(1 for key in top if key in gains)
    ungraded = len(top) - graded
    if not gains:
        return {"value": None, "graded": 0, "ungraded": ungraded, "reason": "no grades"}
    if ungraded > MAX_UNGRADED:
        return {
            "value": None, "graded": graded, "ungraded": ungraded,
            "reason": f"{ungraded} of the top {len(top)} ungraded (more than {MAX_UNGRADED})",
        }
    dcg = sum(gains.get(key, 0.0) / math.log2(i + 2) for i, key in enumerate(top))
    ideal = sorted(gains.values(), reverse=True)[:k]
    idcg = sum(g / math.log2(i + 2) for i, g in enumerate(ideal))
    if idcg == 0:
        return {"value": None, "graded": graded, "ungraded": ungraded, "reason": "every graded card is 'neither'"}
    return {"value": dcg / idcg, "graded": graded, "ungraded": ungraded, "reason": None}


def category_entropy(cards: list[dict]) -> Optional[float]:
    if not cards:
        return None
    counts = Counter(c.get("category") or "(none)" for c in cards)
    n = sum(counts.values())
    return -sum((m / n) * math.log2(m / n) for m in counts.values())


def max_entity_repeats(cards: list[dict]) -> tuple[Optional[int], list[str]]:
    counts: Counter = Counter()
    for card in cards:
        counts.update({str(e) for e in card.get("entities") or () if e})
    if not counts:
        return None, []
    top = max(counts.values())
    return top, sorted(e for e, m in counts.items() if m == top)


def sameness(ranking: list[str], previous: Optional[dict]) -> Optional[int]:
    if not previous:
        return None
    return len(set(ranking[:TOP]) & set((previous.get("served_order") or [])[:TOP]))


def freshness(cards: list[dict]) -> dict:
    ages = [c["price_age_s"] for c in cards if isinstance(c.get("price_age_s"), (int, float))]
    moves = [c["movement_24h"] for c in cards if isinstance(c.get("movement_24h"), (int, float))]
    return {
        "median_age_s": statistics.median(ages) if ages else None,
        "ages_known": len(ages),
        "moved_share": (sum(1 for m in moves if abs(m) >= MOVED_24H_MIN) / len(moves)) if moves else None,
        "moved_count": sum(1 for m in moves if abs(m) >= MOVED_24H_MIN),
        "moves_known": len(moves),
    }


#: The truth gate's flags. A settled card shown WITH its result (a final score,
#: a winner at 100%) is a legitimate seat; only settled-without-result fails.
GATE_FLAGS = ("settled_without_result", "stale", "blend_missing")


def truth_gate(cards: list[dict]) -> dict:
    out = {}
    for flag in GATE_FLAGS:
        out[flag] = sum(1 for c in cards if c.get(flag) is True)
        out[f"{flag}_unknown"] = sum(1 for c in cards if c.get(flag) is None)
    out["failures"] = sum(1 for c in cards if any(c.get(f) is True for f in GATE_FLAGS))
    # Informational, never a failure.
    out["settled_with_result"] = sum(
        1 for c in cards if c.get("settled") is True and c.get("settled_without_result") is False
    )
    return out


def score_fixed_cases(ranking: list[str], cases_path: Path = FIXED_CASES_PATH) -> Optional[dict]:
    """Score a ranked key order against repository fixed cases (#13645)."""
    try:
        doc = load_json(cases_path)
    except (OSError, ValueError):
        return None
    cases = doc.get("cases") if isinstance(doc, dict) else None
    if not isinstance(cases, list) or not cases:
        return None
    pos_by_key = {key: idx + 1 for idx, key in enumerate(ranking)}
    checked = 0
    violations: list[str] = []
    for case in cases:
        if not isinstance(case, dict):
            continue
        limit = case.get("max_preferred_top_n")
        if not isinstance(limit, int) or limit < 1:
            continue
        keys = [str(k) for k in (case.get("item_keys") or ()) if k]
        hit_pos = min((pos_by_key[k] for k in keys if k in pos_by_key), default=None)
        if hit_pos is None:
            continue
        checked += 1
        if hit_pos <= limit:
            violations.append(f"{case.get('case_id')}@{hit_pos}<={limit}")
    return {"checked": checked, "violations": len(violations), "details": violations}


def score_ranking(ranking: list[str], slate: dict, grades: list[dict], previous: Optional[dict]) -> dict:
    by_key = {c.get("item_key"): c for c in slate.get("candidates") or ()}
    cards = [by_key.get(key, {"item_key": key}) for key in ranking[:TOP]]
    repeats, entities = max_entity_repeats(cards)
    return {
        "top": [key for key in ranking[:TOP]],
        "ndcg_founder": ndcg_at(ranking, item_gains(grades, expert=True)),
        "ndcg_kid": ndcg_at(ranking, item_gains(grades, expert=False)),
        "entropy": category_entropy(cards),
        "max_entity_repeats": repeats,
        "repeated_entities": entities,
        "sameness": sameness(ranking, previous),
        "freshness": freshness(cards),
        "truth_gate": truth_gate(cards),
        "fixed_cases": score_fixed_cases(ranking),
    }


# ── replay ──────────────────────────────────────────────────────────────────


def _served_pos(c: dict) -> float:
    pos = c.get("served_position")
    return pos if isinstance(pos, (int, float)) else math.inf


def rank_served(candidates: list[dict]) -> list[dict]:
    return sorted(candidates, key=_served_pos)


def rank_movement(candidates: list[dict]) -> list[dict]:
    """Largest 24h move first; unknown movement last; ties keep served order."""
    def key(c):
        m = c.get("movement_24h")
        return (0 if isinstance(m, (int, float)) else 1, -abs(m) if isinstance(m, (int, float)) else 0, _served_pos(c))
    return sorted(candidates, key=key)


def rank_closest(candidates: list[dict]) -> list[dict]:
    """Probability closest to 50% first; unknown probability last."""
    def key(c):
        p = c.get("probability")
        return (0 if isinstance(p, (int, float)) else 1, abs(p - 0.5) if isinstance(p, (int, float)) else 0, _served_pos(c))
    return sorted(candidates, key=key)


#: Decide 32-C (#12091 / #12376): up to two novelty seats in the opening ten
#: for a returning reader when new generated/round-up cards exist.
NOVELTY_SEATS = 2


def _is_novelty_candidate(c: dict) -> bool:
    key = str(c.get("item_key") or "")
    container = str(c.get("container") or "")
    item_id = str(c.get("item_id") or "")
    if not (
        key.startswith("bundle:roundup:")
        or container.startswith("roundup:")
        or item_id.startswith("roundup:")
    ):
        return False
    return not any(c.get(f) is True for f in GATE_FLAGS)


def rank_novelty(candidates: list[dict], *, seen_keys: Iterable[str] = ()) -> list[dict]:
    """Returning-reader novelty seating (#12376, Decide 32-C): up to two unseen
    generated/round-up cards take seats 9-10 of the opening ten while keeping
    seats 1-8 in their served order."""
    served = rank_served(candidates)
    if len(served) <= TOP:
        return served
    seen = {str(k) for k in seen_keys if k}
    eligible_novelty = [
        c
        for c in served[TOP:]
        if _is_novelty_candidate(c)
        and str(c.get("item_key") or "") not in seen
        and str(c.get("item_id") or "") not in seen
    ][:NOVELTY_SEATS]
    if not eligible_novelty:
        return served
    keep_opening = max(0, TOP - len(eligible_novelty))
    novelty_ids = {id(c) for c in eligible_novelty}
    opening = served[:keep_opening] + eligible_novelty
    tail = served[keep_opening:TOP] + [c for c in served[TOP:] if id(c) not in novelty_ids]
    return opening + tail


BUILTIN_RANKERS: dict[str, Callable[[list[dict]], list]] = {
    "served": rank_served,
    "movement": rank_movement,
    "closest": rank_closest,
    "novelty": rank_novelty,
}


def resolve_ranker(spec: str) -> Callable[[list[dict]], list]:
    if spec in BUILTIN_RANKERS:
        return BUILTIN_RANKERS[spec]
    module, _, name = spec.partition(":")
    if not name:
        raise SystemExit(f"--replay {spec!r}: not a built-in ({', '.join(BUILTIN_RANKERS)}) or module:function")
    return getattr(importlib.import_module(module), name)


def replay(slate: dict, ranker: Callable[[list[dict]], list]) -> list[str]:
    """The ranker's order over the slate's stored candidates, as item keys."""
    out = []
    for entry in ranker([dict(c) for c in slate.get("candidates") or ()]):
        key = entry.get("item_key") if isinstance(entry, dict) else entry
        if key and key not in out:
            out.append(key)
    return out


# ── output ──────────────────────────────────────────────────────────────────


def _fmt_ndcg(n: dict) -> str:
    if n["value"] is None:
        return f"{UNKNOWN} ({n['reason']})"
    if not n["ungraded"]:
        return f"{n['value']:.3f}"
    return f"{n['value']:.3f} — **{n['ungraded']} ungraded** (partial; ungraded = 0)"


def _fmt_age(seconds: Optional[float]) -> str:
    if seconds is None:
        return UNKNOWN
    return f"{seconds / 60:.0f} min" if seconds < 7200 else f"{seconds / 3600:.1f} h"


def _cells(s: dict) -> dict[str, str]:
    f, t = s["freshness"], s["truth_gate"]
    ent = s["entropy"]
    rep = s["max_entity_repeats"]
    return {
        "NDCG@10 (founder)": _fmt_ndcg(s["ndcg_founder"]),
        "NDCG@10 (kids, separate)": _fmt_ndcg(s["ndcg_kid"]),
        "Category entropy (bits, max 3.32)": UNKNOWN if ent is None else f"{ent:.2f}",
        "Max entity repeats": UNKNOWN if rep is None else f"{rep} ({', '.join(s['repeated_entities'][:3])})",
        "Sameness vs previous day": UNKNOWN if s["sameness"] is None else f"{s['sameness']} of {TOP}",
        "Median price age": _fmt_age(f["median_age_s"]) + (f" ({f['ages_known']}/{TOP} known)" if f["median_age_s"] is not None else ""),
        "Moved ≥1 pt in 24h": UNKNOWN if f["moved_share"] is None else f"{f['moved_count']} of {f['moves_known']} known ({f['moved_share']:.0%})",
        "Truth-gate failures (target 0)": (
            f"{t['failures']} — settled without its result {t['settled_without_result']}, "
            f"stale {t['stale']}, blend missing {t['blend_missing']}"
            + (
                f" (unknown: settled-without-result {t['settled_without_result_unknown']}, "
                f"stale {t['stale_unknown']}, blend {t['blend_missing_unknown']})"
                if any(t[f"{k}_unknown"] for k in GATE_FLAGS)
                else ""
            )
        ),
        "Settled, shown with result (info)": str(t["settled_with_result"]),
        **(
            {
                "Fixed cases (#13645) violations": (
                    f"{s['fixed_cases']['violations']}/{s['fixed_cases']['checked']}"
                    + (
                        f" ({', '.join(s['fixed_cases']['details'])})"
                        if s["fixed_cases"]["details"]
                        else ""
                    )
                )
            }
            if isinstance(s.get("fixed_cases"), dict) and s["fixed_cases"].get("checked")
            else {}
        ),
    }


def render(slate: dict, columns: list[tuple[str, dict]], grades: list[dict], previous: Optional[dict]) -> str:
    grades = [doc for doc in grades if not arena.contains_turn(doc)]
    founders = sorted({d.get("grader", "?") for d in grades if d.get("expert") is True})
    kids = sorted({d.get("grader", "?") for d in grades if d.get("expert") is False})
    lines = [
        f"### Ranking scorecard — {slate.get('surface')} slate `{slate.get('slate_id')}`",
        "",
        f"Captured {slate.get('captured_at')} · ranker `{slate.get('ranker_version')}` · "
        f"{len(slate.get('served_order') or [])} served · {len(slate.get('candidates') or [])} candidates · "
        f"founder graders: {', '.join(founders) or 'none'} · kid graders: {', '.join(kids) or 'none'} · "
        f"previous slate: {('`' + str(previous.get('slate_id')) + '` ' + str(previous.get('captured_at'))) if previous else 'none'}",
        "",
        "| Metric | " + " | ".join(name for name, _ in columns) + " |",
        "|---|" + "---|" * len(columns),
    ]
    cells = [_cells(s) for _, s in columns]
    for metric in cells[0]:
        lines.append(f"| {metric} | " + " | ".join(c[metric] for c in cells) + " |")
    by_key = {c.get("item_key"): c for c in slate.get("candidates") or ()}
    for name, s in columns:
        lines += ["", f"**Top ten — {name}:** " + " · ".join(
            f"{i}. {(by_key.get(k) or {}).get('title') or k}" for i, k in enumerate(s["top"], start=1)
        )]
    return "\n".join(lines) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--slate", required=True, type=Path)
    ap.add_argument("--previous", type=Path)
    ap.add_argument("--slates-dir", type=Path)
    ap.add_argument("--grades-dir", type=Path, default=DEFAULT_GRADES_DIR)
    ap.add_argument("--replay", action="append", default=[], help="built-in name or module:function; repeatable")
    args = ap.parse_args(argv)

    slate = load_json(args.slate)
    previous = load_json(args.previous) if args.previous else (
        find_previous(args.slates_dir, slate) if args.slates_dir else None
    )
    grades = load_grades(args.grades_dir, slate.get("slate_id"))
    columns = [("served", score_ranking(list(slate.get("served_order") or []), slate, grades, previous))]
    for spec in args.replay:
        columns.append((f"replay: {spec}", score_ranking(replay(slate, resolve_ranker(spec)), slate, grades, previous)))
    sys.stdout.write(render(slate, columns, grades, previous))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

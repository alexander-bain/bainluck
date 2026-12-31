"""Can a cheaper or faster model write these cards? An offline benchmark (#11042).

The order is fixed, and the code enforces it:

1. **A person first.** A judge model grades cards a person already graded. Until its
   grades agree with that person's well enough (``CalibrationBar``), the judge is not
   calibrated, and ``score_writers`` refuses to use it (``UncalibratedJudge``).
2. **Then the judge.** Writer candidates (the task's default model at lower effort,
   the Sonnet and Haiku models, the replacement text model) write from the same frozen
   inputs, through each writer's own prompt builder and validators. Deterministic
   checks run before any judge sees a card: no betting word or price format the
   writer brought in, no market called a "question", and every percent on the card is
   a percent that was handed in, beside the outcome it belongs to.
3. **Then a person again.** The run ends in a blind pair manifest in the format
   ``/grade/label`` reads (opaque keys, a private key map kept apart), for a person to
   confirm before any default writer changes. This module changes no default.

Nothing here runs by itself. It reads files it is given, writes only outside the
repository, never opens a database, and asks a model only from the command line with
``--live``, never under CI or a test run. One benchmark directory may spend
``HARD_CAP_USD`` in all, across every command run in it: the total is kept in that
directory and no option raises it. Every paid request goes through
``llm_request.complete_chat_detailed`` with an in-memory ledger and one ``JobBudget``,
so a request is reserved at its upper bound before it is sent.

Grades. People grade ``great``, ``keep``, ``fix``, ``dull`` or ``drop`` on
``/grade/label``. For agreement these fold to three: great, keep, and reject (fix,
dull, drop). The grades themselves are private: this module reads them from an export
it is handed and never from the repository.

Two writers are replayed: the Rodeo statement writer and the Discover two-line card
writer. The Daily writer is a staged pipeline with its own level runner
(``guess_daily_eval_runner``) and is not replayed here.

From ``backend`` (DIR is a private directory outside the repository)::

    python3 -m scripts.evals.writer_candidate_benchmark candidates --task guess_rodeo_writer
    python3 -m scripts.evals.writer_candidate_benchmark calibrate --task guess_rodeo_writer \\
        --items data/guess/rodeo_h2h_eval_batch.json --grades GRADES.json \\
        --owner-grader NAME --judge sonnet --out-dir DIR --live
    python3 -m scripts.evals.writer_candidate_benchmark run --inputs FROZEN.json --out-dir DIR --live
    python3 -m scripts.evals.writer_candidate_benchmark score --judge sonnet --out-dir DIR --live
    python3 -m scripts.evals.writer_candidate_benchmark manifest --challenger sonnet --out-dir DIR
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services import llm_models, llm_request  # noqa: E402
from app.services.llm_models import MODELS, UnsupportedModelError, default_model_for_task  # noqa: E402
from app.services.llm_request import (  # noqa: E402
    JobBudget,
    LLMCallRefused,
    MemoryBudgetLedger,
    complete_chat_detailed,
)
from app.utils import card_lines_writer  # noqa: E402
from scripts.evals.cohort_sweep import wilson_interval  # noqa: E402

#: The most one benchmark directory may spend, in US dollars, over all its runs.
HARD_CAP_USD = 1.00

RODEO_TASK = "guess_rodeo_writer"
CARD_LINES_TASK = "discover_card_lines"
JUDGE_MAX_OUTPUT_TOKENS = 1024
JUDGE_TIMEOUT_S = 60.0
#: An Anthropic judge is always asked at an explicit effort, as the existing card judge
#: is, so no task's default effort can change a judge after it was calibrated.
JUDGE_DEFAULT_EFFORT = "high"
CARD_LINES_TIMEOUT_S = 120.0

HUMAN_GRADES = ("great", "keep", "fix", "dull", "drop")
THREE_WAY = ("great", "keep", "reject")
_FOLD = {
    "great": "great",
    "keep": "keep", "shareable": "keep",
    "fix": "reject", "interesting": "reject", "dull": "reject", "drop": "reject", "neither": "reject",
}


class BenchmarkRefused(RuntimeError):
    """The harness will not do what was asked."""


class UncalibratedJudge(BenchmarkRefused):
    """A judge that has not earned agreement with a person may not score writers."""


class LiveCallsDisabled(BenchmarkRefused):
    """No model may be asked here."""


class OutputInsideRepository(BenchmarkRefused):
    """Private results never go where a commit could pick them up."""


class JudgeStopped(Exception):
    """The judge may ask no more in this run (the cap refused)."""


def three_way(grade: Any) -> str:
    """Fold a person's or a judge's grade to great, keep or reject."""
    folded = _FOLD.get(str(grade or "").strip().lower())
    if folded is None:
        raise ValueError(f"unknown grade {grade!r}")
    return folded


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _effort_kwargs(effort: Optional[str]) -> dict[str, Any]:
    return {} if effort is None else {"effort_override": effort}


# ---------------------------------------------------------------------------
# 1. A person first: judge calibration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CalibrationBar:
    """What a judge must show before it may score writers.

    The owner approved these four numbers as proposed (ruled 2026-12-30). They are a
    ruling, not a measured optimum: change them only on a new ruling.
    ``min_use_agreement_low`` is the lower end of the 95% interval on how often judge
    and person agree on use (great or keep) against reject. ``min_reject_recall`` is
    the share of the person's rejects that the judge also rejects: a judge that waves
    bad cards through is the failure that matters when it ranks cheaper writers.
    """

    min_cards: int = 40
    min_per_side: int = 10
    min_use_agreement_low: float = 0.70
    min_reject_recall: float = 0.70


JUDGE_INSTRUCTIONS = (
    "You are grading one card exactly as a careful casual reader would, the way a person "
    "grades it on a phone. You see the same card they see and the same thing to check. "
    "Answer with strict JSON and nothing else: {\"grade\": \"great\" | \"keep\" | \"fix\" | "
    "\"dull\" | \"drop\"}. great: you would show it to a friend. keep: fine as it is. "
    "fix: a real card with a flaw in its words. dull: correct and boring. drop: wrong, "
    "confusing or not worth anyone's time. Do not explain."
)
_JUDGE_CARD_FIELDS = (
    "title", "headline", "category", "date_line", "layout", "preview_rows", "footer_note", "what_to_check",
)
#: What kind of card the judge is looking at, by writer. The judge is told this in the
#: same words when it is measured and when it scores, and is never shown a batch's own
#: grading prompt, whose wording has changed between batches of the very same cards.
JUDGE_CARD_KINDS = {
    RODEO_TASK: (
        "A guessing-game card. The reader sees the statement and the line under it, then guesses the "
        "hidden chance shown here as the answer."
    ),
    CARD_LINES_TASK: (
        "A Discover feed card. The reader sees the name line, the second line if there is one, and "
        "the outcomes with their chances."
    ),
}


@dataclass(frozen=True)
class JudgeSpec:
    """Which judge was measured, on which writer's cards, asked exactly how."""

    task: str
    label: str
    model: str
    effort: Optional[str]
    prompt_digest: str


#: The judge asked when none is named: the one model on the judge list that writes no
#: candidate's cards here, so it can score every candidate. Any other judge is refused
#: its own cards and has to leave that candidate to this one.
DEFAULT_JUDGE = "opus"


def judge_models() -> dict[str, str]:
    """Judge candidates by label, named through the registry only."""
    named = {
        "strongest": llm_models.STRONGEST_MODEL,
        "opus": llm_models.CLAUDE_OPUS_MODEL,
        "sonnet": llm_models.CLAUDE_SONNET_MODEL,
        "haiku": getattr(llm_models, "CLAUDE_HAIKU_MODEL", None),
        "replacement": llm_models.REPLACEMENT_MODEL,
    }
    return {label: model for label, model in named.items() if model and model in MODELS}


def judge_spec(task: str, label: str, effort: Optional[str] = None) -> JudgeSpec:
    models = judge_models()
    if label not in models:
        raise BenchmarkRefused(f"no judge {label!r}; the registry offers {sorted(models)}")
    writer_for(task)  # refuses a task this harness does not replay
    model = models[label]
    if MODELS[model].provider == "anthropic":
        effort = effort or JUDGE_DEFAULT_EFFORT
    try:
        effort = llm_models.validate_effort_override(model, effort)
    except UnsupportedModelError as exc:
        raise BenchmarkRefused(str(exc)) from exc
    asked = {"instructions": JUDGE_INSTRUCTIONS, "fields": _JUDGE_CARD_FIELDS, "kind": JUDGE_CARD_KINDS[task],
             "max_output_tokens": JUDGE_MAX_OUTPUT_TOKENS}
    return JudgeSpec(task=task, label=label, model=model, effort=effort, prompt_digest=_digest(asked)[:16])


def _shown_card(item: Mapping[str, Any]) -> dict[str, Any]:
    card = item.get("card") or {}
    return {name: card.get(name) for name in _JUDGE_CARD_FIELDS}


def judge_messages(item: Mapping[str, Any], task: str) -> list[dict[str, str]]:
    """The judge sees the card a person saw and what kind of card it is; never its key or its batch."""
    payload = {"kind": JUDGE_CARD_KINDS[task], "card": _shown_card(item)}
    return [
        {"role": "system", "content": JUDGE_INSTRUCTIONS},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=True, sort_keys=True)},
    ]


def card_digest(item: Mapping[str, Any]) -> str:
    """One card as shown: its words, rows and check line. Not its key, its batch or its place."""
    return _digest(_shown_card(item))[:24]


def parse_judge_grade(raw_text: str) -> str:
    text = str(raw_text or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("judge_answer_not_json")
    grade = json.loads(text[start : end + 1]).get("grade")
    if grade not in HUMAN_GRADES:
        raise ValueError(f"judge_grade_unknown:{grade!r}")
    return grade


def ask_judge(client: Any, item: Mapping[str, Any], *, spec: JudgeSpec, budget: JobBudget) -> Any:
    """One paid judge request, booked like the existing card judge, under the run's cap."""
    return complete_chat_detailed(
        "guess_daily_second_look",
        client,
        messages=judge_messages(item, spec.task),
        max_output_tokens=JUDGE_MAX_OUTPUT_TOKENS,
        temperature=0.0,
        max_retries=0,
        job_budget=budget,
        model_override=spec.model,
        timeout=JUDGE_TIMEOUT_S,
        **_effort_kwargs(spec.effort),
    )


@dataclass(frozen=True)
class Authors:
    """Which model wrote each blind card: private, and never part of what a grader or a judge is shown.

    A judge never grades its own writing (docs/EVALUATIONS.md, "What earns trust"). A
    blind batch does not say who wrote a card, so that comes from here: ``by_key``
    gives the models that may have written the card at ``"<batch id>/<item key>"``,
    and ``by_batch`` every model that wrote any card of a batch, for a card whose own
    side is not on record. ``None`` among them stands for a card no model wrote. A
    card with no record at all has an unknown author, and is treated as the judge's
    own: nobody can show it is not.
    """

    by_key: Mapping[str, frozenset[Optional[str]]] = field(default_factory=dict)
    by_batch: Mapping[str, frozenset[Optional[str]]] = field(default_factory=dict)

    def of(self, key: str) -> Optional[frozenset[Optional[str]]]:
        """The models that may have written the card at ``key``; ``None`` when nobody recorded it."""
        if key in self.by_key:
            return self.by_key[key]
        return self.by_batch.get(str(key).rpartition("/")[0])


OWN_WRITING, AUTHOR_UNKNOWN = "own_writing", "author_unknown"


def not_independent(spec: JudgeSpec, authors: Authors, keys: Iterable[str]) -> str:
    """Why this judge may not grade the card at these places; empty when it may.

    One card can sit at several places. It is the judge's own if its model may have
    written it at any of them, and of unknown authorship if any place has no record.
    """
    recorded = [authors.of(key) for key in keys]
    if any(models is not None and spec.model in models for models in recorded):
        return OWN_WRITING
    if not recorded or any(models is None for models in recorded):
        return AUTHOR_UNKNOWN
    return ""


def independent_keys(
    spec: JudgeSpec, authors: Authors, shown: Mapping[str, str]
) -> tuple[set[str], dict[str, int]]:
    """The places whose card this judge may grade, and how many distinct cards it may not, by reason.

    ``shown`` gives each place's card digest, so a card is decided once for every
    place it sits at.
    """
    places: dict[str, list[str]] = {}
    for key, card in shown.items():
        places.setdefault(card, []).append(key)
    allowed: set[str] = set()
    left_out = {OWN_WRITING: 0, AUTHOR_UNKNOWN: 0}
    for keys in places.values():
        why = not_independent(spec, authors, keys)
        if why:
            left_out[why] += 1
        else:
            allowed.update(keys)
    return allowed, left_out


def load_authors(paths: Iterable[Path]) -> Authors:
    """Authorship of blind batches, from private files that are never shown to a grader.

    Each file is ``{"batch_id", "models", "items"}``. ``models`` maps a side of the
    comparison to the model that wrote it, or to ``null`` for a side no model wrote.
    ``items`` is optional and maps an item key to ``{"writer": <side>}`` (or
    ``"variant"``), as a private key map does. This harness writes exactly that file
    beside every blind batch it builds. A side with no model named is refused, never
    guessed.
    """
    by_key: dict[str, frozenset[Optional[str]]] = {}
    by_batch: dict[str, frozenset[Optional[str]]] = {}
    for path in paths:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        batch_id = str(payload.get("batch_id") or "").strip()
        models = payload.get("models")
        if not batch_id or batch_id in by_batch or not isinstance(models, Mapping) or not models:
            raise BenchmarkRefused(
                f"{Path(path).name} must give one batch_id, once, and the model that wrote each side of it"
            )
        sides = {str(side): (None if model is None else str(model)) for side, model in models.items()}
        by_batch[batch_id] = frozenset(sides.values())
        for item_key, row in (payload.get("items") or {}).items():
            side = str((row or {}).get("writer") or (row or {}).get("variant") or "")
            if side not in sides:
                raise BenchmarkRefused(f"{Path(path).name} names no model for the side {side!r} of {item_key}")
            by_key[batch_key(batch_id, item_key)] = frozenset({sides[side]})
    return Authors(by_key=by_key, by_batch=by_batch)


@dataclass(frozen=True)
class Calibration:
    spec: JudgeSpec
    bar: CalibrationBar
    confusion: Mapping[str, Mapping[str, int]]  # the person's grade -> the judge's grade -> distinct cards
    ungraded_by_judge: int
    grades_digest: str
    positions: int  # graded places in the batches; one card can sit at several
    repeated_cards: int  # distinct cards the person graded at more than one place
    inconsistent_repeats: int  # of those, cards the person graded both to use and to reject
    own_writing: int  # graded cards left out because the judge's own model wrote them
    author_unknown: int  # graded cards left out because nobody recorded who wrote them
    cards: int
    use_agreement: float
    use_agreement_low: float
    reject_recall: Optional[float]
    use_recall: Optional[float]
    three_way_agreement: float
    reasons: tuple[str, ...]
    fingerprint: str

    @property
    def calibrated(self) -> bool:
        return not self.reasons

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "calibrated": self.calibrated}

    @classmethod
    def from_json(cls, payload: Mapping[str, Any]) -> "Calibration":
        """Rebuilt from the counts, never from a stored verdict: the bar is applied again.

        A file that does not say how many cards were left out as the judge's own was
        made before authorship was checked: its counts may include the judge's own
        writing, so it is no calibration.
        """
        if "own_writing" not in payload or "author_unknown" not in payload:
            raise UncalibratedJudge(
                "this calibration does not record whose cards it left out; calibrate again with --authors"
            )
        return assess(
            JudgeSpec(**payload["spec"]),
            CalibrationBar(**payload["bar"]),
            payload["confusion"],
            ungraded_by_judge=int(payload["ungraded_by_judge"]),
            grades_digest=str(payload["grades_digest"]),
            positions=int(payload.get("positions") or 0),
            repeated_cards=int(payload.get("repeated_cards") or 0),
            inconsistent_repeats=int(payload.get("inconsistent_repeats") or 0),
            own_writing=int(payload["own_writing"]),
            author_unknown=int(payload["author_unknown"]),
        )


def assess(
    spec: JudgeSpec,
    bar: CalibrationBar,
    confusion: Mapping[str, Mapping[str, int]],
    *,
    ungraded_by_judge: int,
    grades_digest: str,
    positions: int = 0,
    repeated_cards: int = 0,
    inconsistent_repeats: int = 0,
    own_writing: int = 0,
    author_unknown: int = 0,
) -> Calibration:
    """Apply the bar to a table of the person's grade against the judge's, one row per distinct card."""
    table = {h: {j: int((confusion.get(h) or {}).get(j, 0)) for j in THREE_WAY} for h in THREE_WAY}
    cards = sum(sum(row.values()) for row in table.values())
    human_reject = sum(table["reject"].values())
    human_use = cards - human_reject
    agree_reject = table["reject"]["reject"]
    agree_use = sum(table[h][j] for h in ("great", "keep") for j in ("great", "keep"))
    interval = wilson_interval(agree_reject + agree_use, cards)
    low = interval[0] if interval else 0.0
    reject_recall = agree_reject / human_reject if human_reject else None

    reasons: list[str] = []
    if cards < bar.min_cards:
        apart = ""
        if own_writing or author_unknown:
            apart = (f" ({own_writing} the judge's own model wrote and {author_unknown} of unknown "
                     "authorship do not count)")
        reasons.append(f"only {cards} cards graded by both{apart}; {bar.min_cards} needed")
    if min(human_reject, human_use) < bar.min_per_side:
        reasons.append(
            f"the person's grades hold {human_use} to use and {human_reject} to reject; "
            f"{bar.min_per_side} of each needed"
        )
    if low < bar.min_use_agreement_low:
        reasons.append(
            f"agreement on use against reject has a lower bound of {low:.2f}; {bar.min_use_agreement_low:.2f} needed"
        )
    if reject_recall is None or reject_recall < bar.min_reject_recall:
        shown = "none to measure" if reject_recall is None else f"{reject_recall:.2f}"
        reasons.append(
            f"the judge rejects {shown} of the cards the person rejected; {bar.min_reject_recall:.2f} needed"
        )
    if ungraded_by_judge:
        reasons.append(f"{ungraded_by_judge} graded cards have no judge grade")

    body = {"spec": asdict(spec), "bar": asdict(bar), "confusion": table,
            "ungraded_by_judge": ungraded_by_judge, "grades_digest": grades_digest,
            "positions": positions, "repeated_cards": repeated_cards, "inconsistent_repeats": inconsistent_repeats,
            "own_writing": own_writing, "author_unknown": author_unknown}
    return Calibration(
        spec=spec, bar=bar, confusion=table, ungraded_by_judge=ungraded_by_judge,
        grades_digest=grades_digest, positions=positions, repeated_cards=repeated_cards,
        inconsistent_repeats=inconsistent_repeats, own_writing=own_writing, author_unknown=author_unknown,
        cards=cards,
        use_agreement=(agree_reject + agree_use) / cards if cards else 0.0,
        use_agreement_low=low,
        reject_recall=reject_recall,
        use_recall=agree_use / human_use if human_use else None,
        three_way_agreement=sum(table[g][g] for g in THREE_WAY) / cards if cards else 0.0,
        reasons=tuple(reasons), fingerprint=_digest(body)[:24],
    )


def calibrate(
    human: Mapping[str, str],
    judged: Mapping[str, str],
    spec: JudgeSpec,
    bar: CalibrationBar = CalibrationBar(),
    *,
    authors: Authors,
    shown: Optional[Mapping[str, str]] = None,
) -> Calibration:
    """Compare a judge's grades with a person's, counting each distinct card once.

    Only cards the judge did not write count (``authors``): agreeing with a person
    about its own cards says nothing about how it will grade anyone else's. A card
    its model wrote, or one of unknown authorship, is left out before the bar is
    applied, so the bar's counts are counts of cards that qualify.

    Both are keyed ``"<batch id>/<item key>"``: an item key alone is a position in
    one batch and repeats in every other. ``shown`` gives each key's card digest. The
    same card can sit at several places (today's default appears in every batch that
    compares a challenger against it): it is one card and one row, not one per place,
    or the cards that repeat would be counted twice toward the bar. Repeats measure
    something else, the person's own consistency, and are reported apart: a card the
    person graded both to use and to reject has no single answer to agree with and is
    left out of the table. Without ``shown`` every key is its own card.
    """
    by_card: dict[str, dict[str, set[str]]] = {}
    places: Counter[str] = Counter()
    allowed, left_out = independent_keys(spec, authors, {key: (shown or {}).get(key) or key for key in human})
    for key, grade in human.items():
        if key not in allowed:
            continue
        card = (shown or {}).get(key) or key
        entry = by_card.setdefault(card, {"person": set(), "judge": set()})
        entry["person"].add(three_way(grade))
        places[card] += 1
        if key in judged:
            entry["judge"].add(three_way(judged[key]))
    confusion: dict[str, dict[str, int]] = {h: {j: 0 for j in THREE_WAY} for h in THREE_WAY}
    ungraded = inconsistent = 0
    for entry in by_card.values():
        person = {"reject" if g == "reject" else "use" for g in entry["person"]}
        if len(person) > 1:
            inconsistent += 1
        elif len(entry["judge"]) != 1:
            ungraded += 1  # no judge grade, or two different ones for one card
        else:
            # great against keep is the person's own shading of one use: take the higher.
            confusion["great" if "great" in entry["person"] else next(iter(entry["person"]))][
                next(iter(entry["judge"]))
            ] += 1
    return assess(
        spec, bar, confusion,
        ungraded_by_judge=ungraded,
        grades_digest=_digest([(key, three_way(human[key]), (shown or {}).get(key)) for key in sorted(human)]),
        positions=len(human),
        repeated_cards=sum(1 for n in places.values() if n > 1),
        inconsistent_repeats=inconsistent,
        own_writing=left_out[OWN_WRITING],
        author_unknown=left_out[AUTHOR_UNKNOWN],
    )


def require_calibrated(
    calibration: Optional[Calibration], spec: JudgeSpec, bar: CalibrationBar = CalibrationBar()
) -> Calibration:
    """Return the calibration, or refuse: none, a failed one, a looser bar, or another judge's."""
    if calibration is None:
        raise UncalibratedJudge("no calibration: measure this judge against a person's grades first")
    if calibration.bar != bar:
        raise UncalibratedJudge("the calibration was made against another bar; calibrate again")
    if not calibration.calibrated:
        raise UncalibratedJudge("this judge did not reach the bar: " + "; ".join(calibration.reasons))
    if calibration.spec != spec:
        raise UncalibratedJudge(
            "the calibration is for another judge: the writer's cards, the model, the effort or the "
            "instructions differ; calibrate this one"
        )
    return calibration


def batch_key(batch_id: Any, item_key: Any) -> str:
    """One card's place in one batch. Empty when either part is missing."""
    batch, key = str(batch_id or "").strip(), str(item_key or "").strip()
    return f"{batch}/{key}" if batch and key else ""


def load_label_items(paths: Iterable[Path], *, task: str) -> dict[str, dict[str, Any]]:
    """One writer's blind label items by ``"<batch id>/<item key>"``, from ``/grade/label`` batch files.

    A judge is measured on one writer's cards and may then score only that writer's.
    So every batch must be that writer's, by its id and by the face of every card in
    it: a batch of another writer's cards is refused, never counted toward the bar.
    """
    writer = writer_for(task)
    items: dict[str, dict[str, Any]] = {}
    batches: set[str] = set()
    for path in paths:
        batch = json.loads(Path(path).read_text(encoding="utf-8"))
        batch_id = str(batch.get("batch_id") or "").strip()
        if not batch_id or batch_id in batches:
            raise ValueError(f"missing or repeated batch id {batch_id!r} in {Path(path).name}")
        batches.add(batch_id)
        batch_items = list(batch.get("items") or ())
        if not batch_id.startswith(writer.batch_prefixes) or not all(writer.shows(item) for item in batch_items):
            raise BenchmarkRefused(
                f"{Path(path).name} (batch {batch_id}) is not a batch of {task} cards; a judge is "
                "measured on one writer's cards at a time"
            )
        for item in batch_items:
            key = batch_key(batch_id, item.get("item_key"))
            if not key or key in items:
                raise ValueError(f"missing or repeated item key {item.get('item_key')!r} in {Path(path).name}")
            items[key] = item
    return items


def load_person_grades(path: Path, *, grader: str) -> dict[str, str]:
    """One person's grades by ``"<batch id>/<item key>"``, from a private ``/grade/label`` export.

    Rows are ``{"slate_id", "item_key", "grade" or "answer", "grader"}``. The slate is
    the batch the person was shown: a row without one counts for no batch, and a grade
    for one batch never stands for the card at the same position in another. Only
    ``grader``'s rows count: a helper's grades never stand in for the owner's. A card
    the person graded twice keeps the later row.
    """
    if not str(grader or "").strip():
        raise ValueError("name the grader whose grades count")
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = payload.get("grades") if isinstance(payload, dict) else payload
    grades: dict[str, str] = {}
    for row in rows or ():
        if str(row.get("grader") or "").strip() != grader:
            continue
        grade = str(row.get("grade") or row.get("answer") or "").strip().lower()
        key = batch_key(row.get("slate_id"), row.get("item_key"))
        if key and grade in _FOLD:
            grades[key] = grade
    return grades


def judge_items(
    items: Mapping[str, Mapping[str, Any]],
    *,
    spec: JudgeSpec,
    client: Any,
    budget: JobBudget,
    authors: Authors,
    known: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """The judge grades each distinct card it did not write, once, in key order, until the cap refuses.

    ``authors`` says who wrote each card. A card the judge's own model wrote, or one
    nobody can say who wrote, is never sent to it and gets no grade, even one saved
    earlier. ``known`` holds grades this same judge already gave, by card digest: a
    grade is kept only for the very card it was given for, wherever that card now
    sits, and is not paid for again. A key is never enough: the same key in another
    batch is another card. One unreadable answer or failed request never ends the run.
    """
    by_card: dict[str, str] = dict(known or {})
    failed: set[str] = set()
    grades: dict[str, str] = {}
    unreadable: list[str] = []
    stopped = ""
    allowed, left_out = independent_keys(spec, authors, {key: card_digest(item) for key, item in items.items()})
    for key in sorted(allowed):
        shown = card_digest(items[key])
        if shown not in by_card and shown not in failed and not stopped:
            try:
                result = ask_judge(client, items[key], spec=spec, budget=budget)
            except LLMCallRefused as exc:
                stopped = f"stopped by the spending cap or a bound: {type(exc).__name__}"
                continue
            except Exception:  # noqa: BLE001 - one failed request never ends the run
                failed.add(shown)
                unreadable.append(key)
                continue
            if result.model != spec.model:
                stopped = f"stopped: the registry asked {result.model} instead of the judge that was named"
                continue
            try:
                by_card[shown] = parse_judge_grade(_response_text(result.response))
            except ValueError:
                failed.add(shown)
                unreadable.append(key)
            if result.cost_usd is None:
                stopped = "stopped: a response carried no usage, so its cost is unknown"
        elif shown in failed:
            unreadable.append(key)
        if shown in by_card:
            grades[key] = by_card[shown]
    return {"spec": asdict(spec), "by_card": by_card, "grades": grades, "unreadable": unreadable,
            "stopped": stopped, "left_out": left_out}


# ---------------------------------------------------------------------------
# Spending: one cap for the whole benchmark directory
# ---------------------------------------------------------------------------

_SPEND_FILE = "spend.json"
_SPEND_LOCK = "spend.lock"


def spent_so_far(out_dir: Path) -> float:
    path = Path(out_dir) / _SPEND_FILE
    if not path.exists():
        return 0.0
    return float(json.loads(path.read_text(encoding="utf-8"))["spent_usd"])


@contextmanager
def capped_spend(out_dir: Path, limit_usd: float = HARD_CAP_USD):
    """A ``JobBudget`` for what this directory has left of ``HARD_CAP_USD``.

    ``limit_usd`` may lower the directory's cap, never raise it. What the run reserves
    is added to the directory's total when it ends, however it ends, counting a
    request whose cost is unknown at its upper bound. Production's shared ledger is
    never read or written: an in-memory ledger stands in, and both daily caps are set
    to the run's remainder and put back afterwards. One run at a time per directory:
    two at once would each count from the same total.
    """
    limit = float(limit_usd)
    if not 0 < limit <= HARD_CAP_USD:
        raise BenchmarkRefused(f"a benchmark may spend at most {HARD_CAP_USD:.2f}; {limit!r} was asked for")
    lock = Path(out_dir) / _SPEND_LOCK
    try:
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        raise BenchmarkRefused(
            f"another run is spending in this directory; if none is, remove {_SPEND_LOCK} and try again"
        ) from None
    try:
        before = spent_so_far(out_dir)
        remaining = round(limit - before, 6)
        if remaining <= 0:
            raise BenchmarkRefused("this benchmark directory has spent its cap; nothing more is asked")
        prior_ledger = llm_request._ledger
        names = (llm_request.DAILY_BUDGET_ENV, llm_request.CARD_WRITER_BUDGET_ENV)
        prior_env = {name: os.environ.get(name) for name in names}
        llm_request.set_ledger(MemoryBudgetLedger())
        for name in names:
            os.environ[name] = str(remaining)
        budget = JobBudget(remaining)
        try:
            yield budget
        finally:
            _write(Path(out_dir) / _SPEND_FILE, {"spent_usd": round(before + budget.spent_usd, 6)})
            for name, value in prior_env.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            llm_request.set_ledger(prior_ledger)
    finally:
        lock.unlink(missing_ok=True)


def assert_live_allowed(live: bool, env: Mapping[str, str] = os.environ) -> None:
    """Models are asked only on purpose, from a person's terminal."""
    if not live:
        raise LiveCallsDisabled("pass --live to ask a model; without it this command asks nobody")
    if any(str(env.get(name) or "").strip().lower() in {"1", "true", "yes"} for name in ("CI", "GITHUB_ACTIONS")):
        raise LiveCallsDisabled("no model is asked under CI")
    if env.get("PYTEST_CURRENT_TEST"):
        raise LiveCallsDisabled("no model is asked from a test run")


def private_dir(path: Path) -> Path:
    """An output directory outside the repository, created if needed."""
    resolved = Path(path).expanduser().resolve()
    if resolved == REPO_ROOT or REPO_ROOT in resolved.parents:
        raise OutputInsideRepository(f"{resolved} is inside the repository; results stay outside it")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def _write(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# 2. Writer candidates
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Candidate:
    """One way to write a task's cards. No model and no effort is today's default."""

    label: str
    model: Optional[str] = None
    effort: Optional[str] = None

    @property
    def is_default(self) -> bool:
        return self.model is None and self.effort is None


DEFAULT_LABEL = "default"
EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
LOWER_EFFORTS = ("high", "medium", "low")


def candidates_for(task: str) -> list[Candidate]:
    """Today's default first, then every cheaper or faster way this harness compares.

    Models are named through the registry only. The Haiku model is a candidate once the
    registry records it (``CLAUDE_HAIKU_MODEL``); until then it is left out, since an
    unrecorded model has no price to reserve.
    """
    default_model = default_model_for_task(task)
    default_spec = MODELS[default_model]
    out = [Candidate(DEFAULT_LABEL)]
    if default_spec.provider == "anthropic" and default_spec.effort in EFFORT_ORDER:
        own = EFFORT_ORDER.index(default_spec.effort)
        out += [
            Candidate(f"default-{effort}", effort=effort)
            for effort in LOWER_EFFORTS
            if EFFORT_ORDER.index(effort) < own
        ]
    named = (
        ("sonnet", llm_models.CLAUDE_SONNET_MODEL),
        ("haiku", getattr(llm_models, "CLAUDE_HAIKU_MODEL", None)),
        ("replacement", llm_models.REPLACEMENT_MODEL),
    )
    for label, model in named:
        if model and model in MODELS and model != default_model:
            out.append(Candidate(label, model=model))
    return out


def candidate_model(task: str, candidate: Candidate) -> str:
    return candidate.model or default_model_for_task(task)


# ---------------------------------------------------------------------------
# Deterministic checks on what a reader would see
# ---------------------------------------------------------------------------

#: Betting words. "odds" is allowed (standing ruling). Lower case and capitalised only:
#: an all-capitals word is a name.
BETTING_WORD_RE = re.compile(
    r"\b(?:[Bb]et(?:s|ting|tor|tors)?|[Ww]ager(?:s|ed|ing)?|[Gg]ambl(?:e|es|ed|er|ers|ing)|"
    r"[Pp]ayouts?|[Pp]arlays?|[Mm]oney\s?lines?|[Bb]ookies?|[Bb]ookmakers?|[Ss]ports\s?books?)\b"
)
#: American prices: +250, -140, with a real or a typographic minus.
PRICE_FORMAT_RE = re.compile(r"(?<![\w.,])[+\u2212-]\d{3,4}(?![\w%]|[.,]\d)")
#: A market is a market. "question" is kept for a sentence that asks one.
MARKET_CALLED_A_QUESTION_RE = re.compile(r"\b(?:questions?|quer(?:y|ies)|quiz(?:zes)?)\b", re.IGNORECASE)
_PERCENT_RE = re.compile(
    r"(?<![\w.])(\d{1,3}(?:\.\d+)?)\s?(?:[%\uFF05\u066A]|percent\b|per[ -]cent\b|pct\b)", re.IGNORECASE
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+")


def percents_in(text: str) -> set[float]:
    return {float(match.group(1)) for match in _PERCENT_RE.finditer(str(text or ""))}


#: Words that hand a percent to the outcome named right after it: "41% for A".
_PERCENT_THEN_NAME_RE = re.compile(r"\s*(?:for|back|backs|backing)\s+(?:the\s+)?", re.IGNORECASE)
#: What ends a clause between a name and its percent: "After A lost, it's 41%" does not put 41% on A.
_CLAUSE_BREAK_RE = re.compile(
    r"[,;:()\u2014\u2013]|\s-\s|^\s*['\u2019]"
    r"|\b(?:while|after|before|as|and|but|with|when|since|until|because|though|although|that|which|who|whose|"
    r"than|over|against|versus|vs|or|if|once|despite)\b",
    re.IGNORECASE,
)
#: What separates two outcomes named one after the other. A joining word does not:
#: in "A and B at 41%" or "A over B at 41%" nobody can say whose the number is.
_STRONG_BREAK_RE = re.compile(r"[,;:()\u2014\u2013]|\s-\s")
_MAX_WORDS_NAME_TO_PERCENT = 6
_QUOTE_MARKS = "\"'`\u2018\u2019\u201c\u201d"


def _same_clause(gap: str) -> bool:
    if gap.strip() == ":":  # a label: "A: 41%"
        return True
    return not _CLAUSE_BREAK_RE.search(gap) and len(gap.split()) <= _MAX_WORDS_NAME_TO_PERCENT


def _attribution_faults(
    sentence: str, by_name: Mapping[str, float], *, yes_no: bool = False, excused: frozenset[float] = frozenset()
) -> list[str]:
    """Outcome percents in one sentence that are not plainly their own outcome's.

    A percent is an outcome's only in one of two tight frames:

    - **name, then percent, in one clause**: "A rose to 41%", "A at 41% lead B", "A:
      41%". The name and the percent are a few words apart with no comma, dash,
      possessive or joining word between them. "After A lost, it's 41%" is not this
      frame.
    - **percent, a linking word, then name**: "41% for A", "41% back A".

    One frame, one outcome: that outcome owns the percent, and a percent that is
    another outcome's is ``percent_on_wrong_outcome``. So "A rose to 33% after beating
    B" puts the number on A, and "After A lost, it's 41% for B" puts it on B. No frame,
    a second outcome named just before the first with only words between them ("A lead
    B at 41%", "A and B at 41%"), or two frames naming different outcomes ("A rose to
    41% for B") is ``percent_not_attributable``: a reader could not tell whose number
    it is either.

    This is strict on purpose and still not a reading of English: it cannot tell "A
    rivals rose to 41%" from "A rose to 41%". The writer is told not to restate a
    card's percents at all, so a line that does must fit a frame exactly.

    A name is a name in any case, and with quotation marks around it: "'no' rose to
    37%" names No just as "No rose to 37%" does.

    A Yes/No board (``yes_no``) is read the same way with one difference: in a
    sentence that holds neither word, a percent is the market's own number, the Yes
    percent the card shows. It must be that one, unless the market's own wording
    carries the figure (``excused``). So "Yes rose to 63% while No fell to 37%" beside
    a card showing Yes 37% is two faults, and "Now at 63%" is one.

    A sentence that holds "yes" or "no" is never read that second way, capital or
    not: nothing here can tell the outcome from the ordinary word, so the word is
    taken for the outcome. "No (37%) gained ground" and "support for no is up,
    reaching 37%" hold No outside both frames: the figure is not the card's unnamed
    number, and nothing says it is No's, so it is ``percent_not_attributable``
    whichever figure it is, exactly as on any other board. "There is no change at 37%"
    reads as No at 37%.
    """
    tokens: list[tuple[int, int, str, float, str]] = []  # start, end, kind, percent, text
    for name in sorted(by_name, key=len, reverse=True):
        # A name in quotation marks takes both marks with it, so the closing one is not
        # read as a possessive or a break between the name and its percent.
        pattern = rf"(?<!\w)(?:[{_QUOTE_MARKS}]{re.escape(name)}[{_QUOTE_MARKS}]|{re.escape(name)})(?!\w)"
        for match in re.finditer(pattern, sentence, re.IGNORECASE):
            if not any(match.start() < end and start < match.end() for start, end, *_ in tokens):
                tokens.append((match.start(), match.end(), "name", by_name[name], name))
    outcome_values = set(by_name.values())
    for match in _PERCENT_RE.finditer(sentence):
        value = float(match.group(1))
        kind = "percent" if value in outcome_values else "other percent"
        tokens.append((match.start(), match.end(), kind, value, match.group(1)))
    tokens.sort()
    side_named = any(kind == "name" for _, _, kind, _, _ in tokens)

    faults: list[str] = []
    for i, (start, end, kind, value, text) in enumerate(tokens):
        if kind != "percent":
            continue
        # Frame one: the outcomes named in the same clause just before the percent.
        before: list[float] = []
        reach, j = start, i - 1
        if j >= 0 and tokens[j][2] == "name" and _same_clause(sentence[tokens[j][1] : reach]):
            before.append(tokens[j][3])
            reach, j = tokens[j][0], j - 1
            # Any outcome named just before that one, with only words between them, is a
            # second candidate for the same percent.
            while j >= 0 and tokens[j][2] == "name" and not _STRONG_BREAK_RE.search(sentence[tokens[j][1] : reach]):
                before.append(tokens[j][3])
                reach, j = tokens[j][0], j - 1
        # Frame two: the outcome named right after it behind a linking word.
        after: list[float] = []
        if i + 1 < len(tokens) and tokens[i + 1][2] == "name":
            if _PERCENT_THEN_NAME_RE.fullmatch(sentence[end : tokens[i + 1][0]]):
                after.append(tokens[i + 1][3])
        owners = before + after
        if yes_no and not owners and not side_named:
            if value != by_name.get("yes", value) and value not in excused:
                faults.append(f"percent_on_wrong_outcome:{text}")
        elif len(owners) != 1:
            faults.append(f"percent_not_attributable:{text}")
        elif owners[0] != value:
            faults.append(f"percent_on_wrong_outcome:{text}")
    return faults


def reader_text_faults(
    texts: Sequence[str],
    *,
    source_text: str = "",
    handed: Sequence[tuple[str, Optional[float]]] = (),
) -> list[str]:
    """Faults in the words a reader would see, with no model involved.

    ``source_text`` is the wording the writer was handed (the market's own name and
    context); ``handed`` is every (outcome name, percent) it was handed. A betting
    word, a price format or a word for "question" is a fault when the writer brought
    it in, not when the market's own name carries it. A percent on the card must be a
    handed percent, exactly, and an outcome's percent must be plainly that outcome's
    (``_attribution_faults``, which also says how a Yes/No board is read).
    """
    faults: set[str] = set()
    source = str(source_text or "")
    source_low = source.lower()
    source_percents = frozenset(percents_in(source))
    allowed = {float(pct) for _, pct in handed if pct is not None} | source_percents
    by_name = {name.strip().lower(): float(pct) for name, pct in handed if name.strip() and pct is not None}
    yes_no_board = bool(by_name) and set(by_name) <= {"yes", "no"}
    for text in texts:
        clean = str(text or "")
        for label, pattern in (
            ("betting_word", BETTING_WORD_RE),
            ("price_format", PRICE_FORMAT_RE),
            ("market_called_a_question", MARKET_CALLED_A_QUESTION_RE),
        ):
            for match in pattern.finditer(clean):
                if match.group(0).lower() not in source_low:
                    faults.add(f"{label}:{match.group(0).lower()}")
        for sentence in _SENTENCE_SPLIT_RE.split(clean):
            for match in _PERCENT_RE.finditer(sentence):
                if float(match.group(1)) not in allowed:
                    faults.add(f"percent_not_handed:{match.group(1)}")
            faults.update(_attribution_faults(sentence, by_name, yes_no=yes_no_board, excused=source_percents))
    return sorted(faults)


# ---------------------------------------------------------------------------
# The two writers this harness can replay
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Written:
    """One candidate's answer for one frozen input, after every deterministic check."""

    status: str  # written | rejected | skipped
    fields: Mapping[str, Any] = field(default_factory=dict)
    faults: tuple[str, ...] = ()
    detail: str = ""


class RodeoWriter:
    """The Rodeo single-card statement writer, through its own prompt and rules."""

    task = RODEO_TASK
    key_prefix = "wb-rodeo"
    #: Batch ids of this writer's blind sets: this harness's and the committed head-to-head's.
    batch_prefixes = ("label-wb-rodeo-pair-", "label-rodeo-pair-")

    @staticmethod
    def shows(item: Mapping[str, Any]) -> bool:
        """Whether a blind label item has the face of a Rodeo game card."""
        card = item.get("card") or {}
        return str(item.get("prompt") or "").endswith("this game card?") and str(
            card.get("category") or ""
        ).startswith("Rodeo")

    def __init__(self) -> None:
        # Imported here: the comparison script loads both provider SDKs at import.
        from app.utils import guess_rodeo_bank
        from scripts import rodeo_head_to_head_800 as head_to_head

        self._bank = guess_rodeo_bank
        self._h2h = head_to_head

    def input_id(self, frozen: Mapping[str, Any]) -> int:
        return int(frozen["market_id"])

    def _market(self, frozen: Mapping[str, Any]) -> Any:
        market = self._h2h._build_market_ns(dict(frozen))
        market.market_metadata = dict(frozen.get("market_metadata") or {})
        return market

    def prompt(self, frozen: Mapping[str, Any], now: datetime) -> str:
        topic = str(frozen["topic"])
        return self._bank._build_writer_prompt(
            market=self._market(frozen),
            outcome_name=str(frozen["outcome_name"]),
            topic=topic,
            tags={"subtopic": str(frozen.get("llm_sport_category") or topic).lower()},
            now=now,
            event=None,
            is_cum_ladder=bool(frozen.get("is_cum_ladder")),
            outcomes_count=int(frozen.get("outcome_count") or 2),
            feedback_summary="",
        )

    def ask(self, client: Any, prompt: str, *, candidate: Candidate, budget: JobBudget) -> Any:
        return complete_chat_detailed(
            "guess_rodeo_writer",
            client,
            messages=[{"role": "user", "content": prompt}],
            max_output_tokens=self._bank.RODEO_WRITER_MAX_OUTPUT_TOKENS,
            temperature=0.1,
            max_retries=0,
            job_budget=budget,
            model_override=candidate.model,
            response_format={"type": "json_object"},
            timeout=self._bank.RODEO_WRITER_CALL_TIMEOUT_S,
            **_effort_kwargs(candidate.effort),
        )

    def check(self, raw_text: str, frozen: Mapping[str, Any], now: datetime) -> Written:
        """The gate production puts on a new Rodeo card, then this harness's own checks.

        The first part follows ``guess_rodeo_bank``'s writer pass call for call (a test
        pins the list of rule families against that file), with no event and with
        ``now`` as the frozen moment.
        """
        from app.utils import guess_rodeo_rules as rules
        from app.utils.daily_label_set import is_placeholder_card_text
        from app.utils.guess_review_score_cards import parse_review_sequel_prompt, validate_review_score_card
        from app.utils.guess_sheet_v3_rules import rodeo_writer_sheet_v3_faults

        market = self._market(frozen)
        outcome = str(frozen["outcome_name"])
        count = int(frozen.get("outcome_count") or 2)
        try:
            statement, sub, sub_sources, is_skip, skip_reason = self._bank._parse_writer_proposal(raw_text)
        except Exception as exc:  # noqa: BLE001 - any unreadable answer is the same rejection
            return Written("rejected", {}, (f"parse_error:{type(exc).__name__}",))
        if is_skip:
            return Written("skipped", {}, (), skip_reason or "writer_skipped")

        handed = self._bank._handed_inputs_for_market(
            market=market, outcome_name=outcome, event=None, outcomes_count=count
        )
        raw_sub = sub
        if not rules.rodeo_sub_label_faults(sub):
            sub = rules.ground_rodeo_sub(sub, sub_sources=sub_sources, handed_inputs=handed)
        sub_faults = rules.machine_sub_faults(sub)
        if raw_sub.strip() and not sub.strip():
            sub_faults = ["ungrounded_sub", *[f for f in sub_faults if f != "empty_sub"]]
        fact_lines = [str(handed["facts"])] if handed.get("facts") else ()
        faults = (
            rules.statement_faults(statement, sub, market_name=market.name, outcome_name=outcome)
            + rules.statement_market_faults(
                statement,
                market_name=market.name,
                outcome_name=outcome,
                resolution_date=market.resolution_date,
                event_commence_time=None,
                edition_year=self._bank._market_edition_year(market, now=now),
                is_cumulative_date_ladder=bool(frozen.get("is_cum_ladder")),
                fact_texts=fact_lines,
            )
            + rules.writer_context_requirement_faults(statement, sub)
            + sub_faults
            + rodeo_writer_sheet_v3_faults(
                statement, sub, market_name=market.name, outcome_name=outcome, market_rules=market.description or ""
            )
        )
        if parse_review_sequel_prompt(statement) is not None:
            review_fault = validate_review_score_card(
                {"kind": "chance", "prompt": statement, "context": sub,
                 "source": {"market_id": market.id, "outcome_name": outcome}},
                market_details={market.id: {
                    "name": market.name, "description": market.description,
                    "market_metadata": market.market_metadata, "facts": fact_lines,
                }},
            )
            if review_fault:
                faults.append(review_fault)
        if is_placeholder_card_text(statement):
            faults.append("placeholder_statement")

        fields = {"prompt": statement, "sub": sub or raw_sub}
        if not faults and self._h2h.is_owner_rated_statement(statement):
            faults.append("already_owner_rated")  # a card the owner has graded is not blind to him
        # The card is a guess: its percent is the answer and is never handed to the
        # reader, so the only percents allowed are those in the market's own wording.
        source = f"{market.name} {market.description or ''}"
        faults = [
            *faults,
            *reader_text_faults([statement, sub], source_text=source),
            *self.grounding_faults(statement, sub, frozen),
        ]
        return Written("rejected" if faults else "written", fields, tuple(faults))

    @staticmethod
    def grounding_faults(statement: str, sub: str, frozen: Mapping[str, Any]) -> list[str]:
        """The statement is about the handed market and outcome, and nothing else.

        The writer's own rules check the statement's form, not whose market it is: a
        statement about another club passes them. So the Discover writer's truth guard
        is applied here too. Every number, date and bound of the market's name, and of
        the outcome's name when it is more than Yes or No, must be in the statement;
        every name must be in the statement or its second line.
        """
        handed = [str(frozen.get("name") or "")]
        outcome = str(frozen.get("outcome_name") or "").strip()
        if outcome.lower() not in {"yes", "no", ""}:
            handed.append(outcome)
        faults: list[str] = []
        for source in handed:
            _, reasons = card_lines_writer.written_title_preserves_market_facts(source, statement)
            for reason in reasons:
                kind, _, name = reason.partition(":")
                if kind == "missing_name" and re.search(
                    rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", sub, re.IGNORECASE
                ):
                    continue
                faults.append(f"not_grounded:{reason}")
        return sorted(set(faults))

    @staticmethod
    def _result(frozen: Mapping[str, Any], sides: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
        return {"candidate": dict(frozen), "writers": {k: {"status": "written", **v} for k, v in sides.items()}}

    def card_item(self, frozen: Mapping[str, Any], fields: Mapping[str, Any]) -> dict[str, Any]:
        items, _, _ = self._h2h._build_blind_batch_from_results([self._result(frozen, {"current": fields})], seed=0)
        return items[0]

    def blind_items(self, pairs: Sequence[Mapping[str, Any]], *, seed: int):
        results = [
            self._result(pair["frozen"], {"current": pair["default"], "challenger": pair["challenger"]})
            for pair in pairs
        ]
        items, key_map, _ = self._h2h._build_blind_batch_from_results(results, seed=seed)
        sides = {"current": DEFAULT_LABEL, "challenger": "challenger"}
        return items, {key: {**row, "writer": sides[row["writer"]]} for key, row in key_map.items()}


class CardLinesWriter:
    """The Discover two-line card writer, through its own prompt and truth guard."""

    task = CARD_LINES_TASK
    key_prefix = "wb-lines"
    #: Batch ids of this writer's blind sets: this harness's and the committed card-lines set's.
    batch_prefixes = ("label-wb-lines-pair-", "label-card-lines-pair-")

    @staticmethod
    def shows(item: Mapping[str, Any]) -> bool:
        """Whether a blind label item has the face of a Discover card."""
        return str(item.get("prompt") or "") == card_lines_writer.CARD_LINES_PROMPT

    def __init__(self) -> None:
        from app.utils import guess_rodeo_bank

        self._max_output_tokens = int(guess_rodeo_bank.RODEO_WRITER_MAX_OUTPUT_TOKENS)

    def input_id(self, frozen: Mapping[str, Any]) -> int:
        return int((frozen.get("data") or {})["id"])

    def handed(self, frozen: Mapping[str, Any]) -> list[tuple[str, Optional[float]]]:
        """Every outcome and percent the card shows, then any other the writer was handed.

        The rows come from the card builder itself, never from a second reading of the
        input: a Yes/No card handed only its Yes row still shows No at the remainder,
        and a line is checked against what a reader will see beside it.
        """
        shown = card_lines_writer.build_discover_card_lines_item(
            item_key="card", feed_item=frozen, name_line="-", second_line=""
        )["card"]["preview_rows"]
        out: list[tuple[str, Optional[float]]] = [
            (str(row.get("label") or ""), None if row.get("percent") is None else float(row["percent"]))
            for row in shown
        ]
        on_card = {name.strip().lower() for name, _ in out}
        for outcome in (frozen.get("data") or {}).get("top_outcomes") or ():
            name = str(outcome.get("name") or "")
            if name.strip().lower() in on_card:
                continue
            pct = outcome.get("rendered_percent")
            if pct is None and outcome.get("probability") is not None:
                pct = int(round(float(outcome["probability"]) * 100))
            out.append((name, None if pct is None else float(pct)))
        return out

    def _source_text(self, frozen: Mapping[str, Any]) -> str:
        name = str((frozen.get("data") or {}).get("name") or "")
        today = card_lines_writer.normalize_today_second_line(
            market_name=name,
            headline=frozen.get("headline"),
            context_summary=frozen.get("context_summary"),
            reason=frozen.get("reason"),
        )
        return f"{name} {today or ''}"

    def prompt(self, frozen: Mapping[str, Any], now: datetime) -> str:
        return card_lines_writer.build_card_lines_prompt(frozen)

    def ask(self, client: Any, prompt: str, *, candidate: Candidate, budget: JobBudget) -> Any:
        return complete_chat_detailed(
            "discover_card_lines",
            client,
            messages=[{"role": "user", "content": prompt}],
            max_output_tokens=self._max_output_tokens,
            temperature=0.1,
            max_retries=0,
            job_budget=budget,
            model_override=candidate.model,
            timeout=CARD_LINES_TIMEOUT_S,
            **_effort_kwargs(candidate.effort),
        )

    def check(self, raw_text: str, frozen: Mapping[str, Any], now: datetime) -> Written:
        try:
            name_line, second_line = card_lines_writer.parse_card_lines_response(raw_text)
        except Exception as exc:  # noqa: BLE001 - any unreadable answer is the same rejection
            return Written("rejected", {}, (f"parse_error:{type(exc).__name__}",))
        fields = {"name_line": name_line, "second_line": second_line}
        faults = card_lines_writer.validate_card_lines(
            source_title=str((frozen.get("data") or {}).get("name") or "").strip(),
            name_line=name_line,
            second_line=second_line,
        )
        faults = [
            *faults,
            *reader_text_faults(
                [name_line, second_line], source_text=self._source_text(frozen), handed=self.handed(frozen)
            ),
        ]
        return Written("rejected" if faults else "written", fields, tuple(sorted(set(faults))))

    def card_item(self, frozen: Mapping[str, Any], fields: Mapping[str, Any]) -> dict[str, Any]:
        return card_lines_writer.build_discover_card_lines_item(
            item_key="card",
            feed_item=frozen,
            name_line=str(fields["name_line"]),
            second_line=str(fields.get("second_line") or ""),
        )

    def blind_items(self, pairs: Sequence[Mapping[str, Any]], *, seed: int):
        paired = [
            {
                "market_id": self.input_id(pair["frozen"]),
                "feed_item": pair["frozen"],
                "source_title": str((pair["frozen"].get("data") or {}).get("name") or ""),
                "today": pair["default"],
                "writer": pair["challenger"],
            }
            for pair in pairs
        ]
        items, key_map, _ = card_lines_writer.build_blind_card_lines_batch(paired, seed=seed)
        sides = {"today": DEFAULT_LABEL, "writer": "challenger"}
        return items, {
            key: {"writer": sides[row["variant"]], **{k: v for k, v in row.items() if k != "variant"}}
            for key, row in key_map.items()
        }


def writer_for(task: str):
    if task == RODEO_TASK:
        return RodeoWriter()
    if task == CARD_LINES_TASK:
        return CardLinesWriter()
    raise BenchmarkRefused(
        f"{task!r} is not replayed here. The Daily writer is a staged pipeline with its own "
        "level runner (scripts/evals/guess_daily_eval_runner.py)."
    )


def frozen_by_id(writer: Any, frozen_inputs: Iterable[Mapping[str, Any]]) -> dict[int, Mapping[str, Any]]:
    """Frozen inputs by id, in id order. Two inputs with one id are refused.

    Every answer is kept under its input's id, so a repeated id would leave one row
    for two inputs: paid for twice, counted once, and paired twice from the last
    answer. One input per market.
    """
    by_id: dict[int, Mapping[str, Any]] = {}
    for frozen in frozen_inputs:
        input_id = writer.input_id(frozen)
        if input_id in by_id:
            raise BenchmarkRefused(f"two frozen inputs share the id {input_id}; give each market once")
        by_id[input_id] = frozen
    return dict(sorted(by_id.items()))


def load_frozen_inputs(path: Path) -> tuple[str, datetime, list[dict[str, Any]]]:
    """``{"task", "frozen_at", "inputs": [...]}``: saved market inputs and the moment they were saved."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    frozen_at = datetime.fromisoformat(str(payload["frozen_at"]).replace("Z", "+00:00"))
    if frozen_at.tzinfo is None:
        raise ValueError("frozen_at needs a time zone")
    inputs = list(payload["inputs"])
    if not inputs:
        raise ValueError("no frozen inputs")
    return str(payload["task"]), frozen_at, inputs


# ---------------------------------------------------------------------------
# Running candidates
# ---------------------------------------------------------------------------


def _response_text(response: Any) -> str:
    choices = getattr(response, "choices", None)
    if choices:
        return str(getattr(getattr(choices[0], "message", None), "content", "") or "")
    blocks = getattr(response, "content", None) or []
    if isinstance(blocks, str):
        return blocks
    return "\n".join(str(getattr(block, "text", "") or "") for block in blocks if getattr(block, "text", None))


def run_writers(
    task: str,
    frozen_inputs: Sequence[Mapping[str, Any]],
    candidates: Sequence[Candidate],
    *,
    clients: Mapping[str, Any],
    budget: JobBudget,
    frozen_at: datetime,
    reuse: Optional[Mapping[str, Mapping[str, Any]]] = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Every candidate writes every frozen input, in a fixed order, until the cap refuses.

    ``clients`` maps a provider to its SDK client; a candidate whose provider has no
    client is recorded as not run. ``reuse`` holds rows from an earlier run of the same
    inputs, keyed ``"<input id>/<label>"``: an answered row is kept instead of being
    paid for again, but only if it came from the same model at the same effort for the
    same prompt, and only its answer is kept: the answer is checked again here, so a
    card an older rule let through is not carried forward as good. A row with no
    stored answer is asked again. A label is a name, and what it names can change (a new default, a
    changed prompt): an old answer is never passed off as the new candidate's. A refusal by the budget stops the run, and what was not asked is
    recorded as ``not_run``. The prompt is built as of ``frozen_at``, so a rerun asks
    the same thing.
    """
    writer = writer_for(task)
    ordered = list(frozen_by_id(writer, frozen_inputs).values())  # refuses a repeated id before any request
    rows: dict[str, dict[str, Any]] = {}
    stopped = ""
    for frozen in ordered:
        prompt = writer.prompt(frozen, frozen_at)
        for candidate in candidates:
            row_key = f"{writer.input_id(frozen)}/{candidate.label}"
            model = candidate_model(task, candidate)
            provider = MODELS[model].provider
            base = {"input_id": writer.input_id(frozen), "label": candidate.label, "model": model,
                    "effort": candidate.effort, "prompt_digest": _digest(prompt)[:16]}
            earlier = (reuse or {}).get(row_key)
            if (
                earlier
                and earlier.get("status") in _ANSWERED
                and isinstance(earlier.get("raw"), str)
                and all(earlier.get(name) == base[name] for name in ("model", "effort", "prompt_digest"))
            ):
                # The answer is kept, so it is not paid for twice. Its verdict is not:
                # the stored answer is checked again by the rules as they stand.
                rows[row_key] = {**earlier, **_verdict(writer.check(earlier["raw"], frozen, frozen_at))}
                continue
            if stopped:
                rows[row_key] = {**base, "status": "not_run", "detail": stopped}
                continue
            if provider not in clients:
                rows[row_key] = {**base, "status": "not_run", "detail": f"no {provider} client"}
                continue
            started = clock()
            try:
                result = writer.ask(clients[provider], prompt, candidate=candidate, budget=budget)
            except LLMCallRefused as exc:
                stopped = f"stopped by the spending cap or a bound: {type(exc).__name__}"
                rows[row_key] = {**base, "status": "not_run", "detail": stopped}
                continue
            except Exception as exc:  # noqa: BLE001 - one failed request never ends the run
                rows[row_key] = {**base, "status": "error", "detail": type(exc).__name__}
                continue
            elapsed = clock() - started
            if result.model != model:
                # A retired model is swapped for its replacement by the registry: that
                # answer is not this candidate's, and is never compared as if it were.
                rows[row_key] = {**base, "status": "error", "detail": f"the registry asked {result.model} instead",
                                 "cost_usd": result.cost_usd}
                continue
            raw = _response_text(result.response) or "{}"
            rows[row_key] = {
                **base,
                **_verdict(writer.check(raw, frozen, frozen_at)),
                "raw": raw,
                "cost_usd": result.cost_usd,
                "seconds": round(elapsed, 3),
            }
            if result.cost_usd is None:
                # An answer with no usage has an unknown cost: its reservation stays
                # held, and nothing more is bought on a total nobody can state.
                stopped = "stopped: a response carried no usage, so its cost is unknown"
    return {
        "task": task,
        "frozen_at": frozen_at.isoformat(),
        "inputs_digest": _digest(ordered),
        "frozen": ordered,
        "candidates": [asdict(c) for c in candidates],
        "rows": rows,
        "stopped": stopped,
    }


#: A row that holds a model's answer. Its verdict is worked out from ``raw``, never trusted as stored.
_ANSWERED = ("written", "rejected", "skipped")


def _verdict(written: Written) -> dict[str, Any]:
    return {"status": written.status, "fields": dict(written.fields), "faults": list(written.faults),
            "detail": written.detail}


def rechecked(results: Mapping[str, Any]) -> dict[str, Any]:
    """The same results with every answer checked again, as of the frozen moment.

    A stored verdict is only as good as the rules that gave it: a card accepted
    before a rule was added would otherwise stay accepted. So what is kept is the
    model's answer (``raw``), and whoever scores or pairs cards reads the verdict
    off that answer with the rules as they stand. No model is asked. A row that
    claims an answer but holds none cannot be checked, and is ``unchecked``: it is
    never scored or paired.
    """
    writer = writer_for(results["task"])
    inputs = frozen_by_id(writer, results["frozen"])
    frozen_at = datetime.fromisoformat(str(results["frozen_at"]))
    rows: dict[str, dict[str, Any]] = {}
    for row_key, row in results["rows"].items():
        row = dict(row)
        if row.get("status") in _ANSWERED:
            raw = row.get("raw")
            if isinstance(raw, str) and row.get("input_id") in inputs:
                row.update(_verdict(writer.check(raw, inputs[row["input_id"]], frozen_at)))
            else:
                row.update(status="unchecked", fields={}, faults=[],
                           detail="no stored answer to check again; run it again")
        rows[row_key] = row
    return {**results, "rows": rows}


def _usable(row: Optional[Mapping[str, Any]]) -> bool:
    return row is not None and row.get("status") == "written" and not row.get("faults")


def summarize(results: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Per candidate: how many cards it was asked for, how many passed every check, time and cost."""
    out: dict[str, dict[str, Any]] = {}
    for row_key in sorted(results["rows"]):
        row = results["rows"][row_key]
        tally = out.setdefault(row["label"], {
            "asked": 0, "passed_checks": 0, "statuses": Counter(), "faults": Counter(),
            "seconds": [], "cost_usd": 0.0, "cost_unknown": 0,
        })
        tally["statuses"][row["status"]] += 1
        if row["status"] == "not_run":
            continue
        tally["asked"] += 1
        tally["passed_checks"] += int(_usable(row))
        tally["faults"].update(str(fault).split(":")[0] for fault in row.get("faults") or ())
        if row.get("seconds") is not None:
            tally["seconds"].append(row["seconds"])
        if row["status"] == "error":
            continue
        if row.get("cost_usd") is None:
            tally["cost_unknown"] += 1
        else:
            tally["cost_usd"] += float(row["cost_usd"])
    for tally in out.values():
        seconds = sorted(tally.pop("seconds"))
        tally["median_seconds"] = seconds[len(seconds) // 2] if seconds else None
        tally["statuses"] = dict(tally["statuses"])
        tally["faults"] = dict(tally["faults"])
        tally["cost_usd"] = round(tally["cost_usd"], 6)
    return out


# ---------------------------------------------------------------------------
# Scoring writers with a judge: only a calibrated one
# ---------------------------------------------------------------------------


def score_writers(
    results: Mapping[str, Any],
    *,
    judge: Callable[[Mapping[str, Any]], str],
    spec: JudgeSpec,
    calibration: Optional[Calibration],
    bar: CalibrationBar = CalibrationBar(),
) -> dict[str, dict[str, Any]]:
    """A calibrated judge grades every card that passed the deterministic checks.

    Raises ``UncalibratedJudge`` before the judge is asked anything. ``judge`` returns
    a grade for one blind card item, or raises ``JudgeStopped`` when it may ask no
    more. The result is advice on which pair to put in front of a person, never a
    verdict: only a person's blind grades can back a change of default.

    A judge never grades its own writing. A card the judge's model wrote, at any
    effort, is counted under ``own_writing`` and not shown to it; so is the same
    card written by another candidate. Score those with a judge that wrote none.
    """
    require_calibrated(calibration, spec, bar)
    if spec.task != results["task"]:
        raise UncalibratedJudge(f"this judge was calibrated on {spec.task} cards, not {results['task']}")
    results = rechecked(results)  # a stored verdict is never what gets a card in front of the judge
    writer = writer_for(results["task"])
    inputs = frozen_by_id(writer, results["frozen"])
    scores: dict[str, dict[str, Any]] = {}
    # Candidates that wrote the same card share one outcome, whatever it is: one
    # judgment, one unreadable answer, or none once the judge has had to stop. A card
    # is never asked about twice, so no candidate is covered where its twin is not.
    seen: dict[str, Optional[str]] = {}
    stopped = False
    cards = {
        row_key: writer.card_item(inputs[row["input_id"]], row["fields"])
        for row_key, row in sorted(results["rows"].items())
        if _usable(row)
    }
    # A judge never grades its own writing: a card its model wrote is not shown to it,
    # for that candidate or for any other that happened to write the very same card.
    own = {card_digest(cards[row_key]) for row_key in cards if results["rows"][row_key].get("model") == spec.model}
    for row_key, item in cards.items():
        row = results["rows"][row_key]
        tally = scores.setdefault(
            row["label"], {"judged": 0, "great": 0, "keep": 0, "reject": 0, "not_judged": 0, OWN_WRITING: 0}
        )
        shown = card_digest(item)
        if shown in own:
            tally[OWN_WRITING] += 1
            continue
        if shown not in seen and not stopped:
            try:
                seen[shown] = three_way(judge(item))
            except JudgeStopped:
                stopped = True
            except ValueError:
                seen[shown] = None
        grade = seen.get(shown)
        if grade is None:
            tally["not_judged"] += 1
            continue
        tally["judged"] += 1
        tally[grade] += 1
    for tally in scores.values():
        use = tally["great"] + tally["keep"]
        interval = wilson_interval(use, tally["judged"])
        tally["use_rate"] = use / tally["judged"] if tally["judged"] else None
        tally["use_rate_interval"] = [round(x, 4) for x in interval] if interval else None
    return scores


# ---------------------------------------------------------------------------
# 3. A person again: the blind pair manifest
# ---------------------------------------------------------------------------


def default_seed(results: Mapping[str, Any], challenger: str) -> int:
    """The shuffle is fixed by the inputs and the challenger, so a rerun gives the same manifest."""
    return int(_digest([results["task"], results["inputs_digest"], challenger])[:8], 16)


def build_pair_manifest(
    results: Mapping[str, Any],
    *,
    challenger: str,
    seed: Optional[int] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Today's default against one challenger, as blind pairs for ``/grade/label``.

    An input is in the manifest only where both sides wrote a card that passed every
    deterministic check: a pair with one side missing cannot be compared blind. The
    first return value is what graders see, with opaque keys in shuffled order; the
    second says which side is which and stays private. Needs no judge: a person may
    always be asked.
    """
    if challenger == DEFAULT_LABEL:
        raise BenchmarkRefused("the challenger is compared against the default; name another candidate")
    results = rechecked(results)  # nor what gets one in front of a person
    writer = writer_for(results["task"])
    rows = results["rows"]
    pairs, left_out = [], Counter()
    for input_id, frozen in frozen_by_id(writer, results["frozen"]).items():
        ours, theirs = rows.get(f"{input_id}/{DEFAULT_LABEL}"), rows.get(f"{input_id}/{challenger}")
        for side, row in ((DEFAULT_LABEL, ours), ("challenger", theirs)):
            if not _usable(row):
                why = "missing" if row is None else ("faults" if row["status"] == "written" else row["status"])
                left_out[f"{side}:{why}"] += 1
        if _usable(ours) and _usable(theirs):
            pairs.append({"frozen": frozen, "default": ours["fields"], "challenger": theirs["fields"]})
    if not pairs:
        raise BenchmarkRefused(f"no input has a usable card from both the default and {challenger!r}")
    used_seed = default_seed(results, challenger) if seed is None else int(seed)
    items, key_map = writer.blind_items(pairs, seed=used_seed)
    public_items, private = [], {}
    for index, item in enumerate(items, start=1):
        key = f"{writer.key_prefix}-{index:03d}"
        row = dict(key_map[item["item_key"]])
        row["writer"] = challenger if row["writer"] == "challenger" else DEFAULT_LABEL
        private[key] = row
        public_items.append({**item, "item_key": key})
    # The id covers every card as shown and its key, so a person's grades for this
    # batch can never be read against another set or another order of cards.
    batch_id = f"label-{writer.key_prefix}-pair-{_digest([challenger, used_seed, public_items])[:12]}"
    # Which model wrote each side stays in the private file, in the shape
    # ``load_authors`` reads: a judge can then be kept away from its own cards without
    # anything about authorship reaching the blind batch.
    models = {label: rows[f"{input_id}/{label}"]["model"] for input_id in frozen_by_id(writer, results["frozen"])
              for label in (DEFAULT_LABEL, challenger) if f"{input_id}/{label}" in rows}
    key_file = {
        "batch_id": batch_id, "task": results["task"], "challenger": challenger, "seed": used_seed,
        "pairs": len(pairs), "left_out": dict(left_out), "models": models, "items": private,
    }
    return {"batch_id": batch_id, "items": public_items}, key_file


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _build_clients(live: bool) -> dict[str, Any]:
    """Provider SDK clients from the caller's own environment: the one way to a live model."""
    assert_live_allowed(live)
    clients: dict[str, Any] = {}
    if os.environ.get("ANTHROPIC_API_KEY"):
        import anthropic

        clients["anthropic"] = anthropic.Anthropic()
    if os.environ.get("OPENAI_API_KEY"):
        from openai import OpenAI

        clients["openai"] = OpenAI()
    if not clients:
        raise LiveCallsDisabled("no provider key in this environment")
    return clients


def _judge_client(spec: JudgeSpec, live: bool) -> Any:
    provider = MODELS[spec.model].provider
    clients = _build_clients(live)
    if provider not in clients:
        raise LiveCallsDisabled(f"no {provider} key in this environment for judge {spec.label!r}")
    return clients[provider]


def _read(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cmd_candidates(args: argparse.Namespace) -> int:
    for candidate in candidates_for(args.task):
        model = candidate_model(args.task, candidate)
        effort = candidate.effort or MODELS[model].effort or "-"
        print(f"{candidate.label:16} {model:24} effort {effort}")
    if getattr(llm_models, "CLAUDE_HAIKU_MODEL", None) is None:
        print("haiku            not in the registry yet, so it is left out")
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    out_dir = private_dir(Path(args.out_dir))
    spec = judge_spec(args.task, args.judge, args.judge_effort or None)
    items = load_label_items([Path(p) for p in args.items], task=args.task)
    authors = load_authors([Path(p) for p in args.authors])
    human = {k: g for k, g in load_person_grades(Path(args.grades), grader=args.owner_grader).items() if k in items}
    judged_path = out_dir / f"judged-{args.task}-{args.judge}.json"
    judged = _read(judged_path) if judged_path.exists() else {}
    by_card = dict(judged.get("by_card") or {}) if judged.get("spec") == asdict(spec) else {}
    graded_items = {key: items[key] for key in human}
    if args.live:
        client = _judge_client(spec, True)
        with capped_spend(out_dir, float(args.max_usd)) as budget:
            judged = judge_items(graded_items, spec=spec, client=client, budget=budget, authors=authors, known=by_card)
        _write(judged_path, judged)
        by_card = judged["by_card"]
    # A saved grade counts only for the very card it was given for, never for a key.
    shown = {key: card_digest(item) for key, item in graded_items.items()}
    judge_grades = {key: by_card[digest] for key, digest in shown.items() if digest in by_card}
    calibration = calibrate(human, judge_grades, spec, authors=authors, shown=shown)
    _write(out_dir / f"calibration-{args.task}-{args.judge}.json", calibration.to_json())
    print(f"distinct cards graded by both: {calibration.cards} (at {calibration.positions} places)")
    if calibration.own_writing or calibration.author_unknown:
        print(
            f"left out, never shown to the judge: {calibration.own_writing} its own model wrote, "
            f"{calibration.author_unknown} of unknown authorship"
        )
    if calibration.repeated_cards:
        print(
            f"cards the person graded more than once: {calibration.repeated_cards}; "
            f"graded both to use and to reject, and left out: {calibration.inconsistent_repeats}"
        )
    print(
        f"agreement on use against reject: {calibration.use_agreement:.2f} "
        f"(lower bound {calibration.use_agreement_low:.2f})"
    )
    print("calibrated" if calibration.calibrated else "NOT calibrated: " + "; ".join(calibration.reasons))
    return 0 if calibration.calibrated else 1


def cmd_run(args: argparse.Namespace) -> int:
    out_dir = private_dir(Path(args.out_dir))
    task, frozen_at, inputs = load_frozen_inputs(Path(args.inputs))
    wanted = set(args.only.split(",")) if args.only else None
    candidates = [c for c in candidates_for(task) if wanted is None or c.label in wanted or c.is_default]
    results_path = out_dir / "results.json"
    reuse = None
    if results_path.exists():
        earlier = _read(results_path)
        if earlier.get("inputs_digest") == _digest(sorted(inputs, key=writer_for(task).input_id)):
            reuse = earlier["rows"]
    clients = _build_clients(bool(args.live))
    with capped_spend(out_dir, float(args.max_usd)) as budget:
        results = run_writers(
            task, inputs, candidates, clients=clients, budget=budget, frozen_at=frozen_at, reuse=reuse
        )
    _write(results_path, results)
    _write(out_dir / "summary.json", summarize(results))
    print(json.dumps(summarize(results), indent=2, default=str))
    return 0


def cmd_score(args: argparse.Namespace) -> int:
    out_dir = private_dir(Path(args.out_dir))
    results = _read(out_dir / "results.json")
    spec = judge_spec(results["task"], args.judge, args.judge_effort or None)
    calibration_path = out_dir / f"calibration-{results['task']}-{args.judge}.json"
    calibration = Calibration.from_json(_read(calibration_path)) if calibration_path.exists() else None
    require_calibrated(calibration, spec)  # before any key is read or any model is asked
    client = _judge_client(spec, bool(args.live))
    with capped_spend(out_dir, float(args.max_usd)) as budget:

        def judge(item: Mapping[str, Any]) -> str:
            try:
                result = ask_judge(client, item, spec=spec, budget=budget)
            except LLMCallRefused as exc:
                raise JudgeStopped from exc
            if result.model != spec.model:
                raise JudgeStopped
            return parse_judge_grade(_response_text(result.response))

        scores = score_writers(results, judge=judge, spec=spec, calibration=calibration)
    _write(out_dir / f"scores-{args.judge}.json", {"calibration": calibration.fingerprint, "scores": scores})
    print(json.dumps(scores, indent=2))
    return 0


def cmd_manifest(args: argparse.Namespace) -> int:
    out_dir = private_dir(Path(args.out_dir))
    public, key_file = build_pair_manifest(_read(out_dir / "results.json"), challenger=args.challenger, seed=args.seed)
    _write(out_dir / "blind_batch.json", public)
    _write(out_dir / "key_map.private.json", key_file)
    print(f"{key_file['pairs']} pairs, {len(public['items'])} blind cards, batch {public['batch_id']}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Offline benchmark of cheaper or faster card writers (#11042)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def spending(p: argparse.ArgumentParser) -> None:
        p.add_argument("--out-dir", required=True, help="a private directory outside the repository")
        p.add_argument("--max-usd", type=float, default=HARD_CAP_USD, help="lower the cap; it cannot be raised")
        p.add_argument("--live", action="store_true", help="ask models; without it nobody is asked")

    p = sub.add_parser("candidates", help="list the writer candidates for a task")
    p.add_argument("--task", required=True, choices=(RODEO_TASK, CARD_LINES_TASK))
    p.set_defaults(func=cmd_candidates)

    p = sub.add_parser("calibrate", help="measure a judge against a person's grades")
    p.add_argument("--task", required=True, choices=(RODEO_TASK, CARD_LINES_TASK))
    p.add_argument("--items", nargs="+", required=True, help="blind batch files the person graded")
    p.add_argument("--grades", required=True, help="a private export of the grades")
    p.add_argument("--owner-grader", required=True, help="the grader whose grades count")
    p.add_argument(
        "--authors", nargs="+", required=True,
        help="private files saying which model wrote each side of each batch; a judge never grades its own writing",
    )
    p.add_argument("--judge", default=DEFAULT_JUDGE)
    p.add_argument("--judge-effort", default="")
    spending(p)
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("run", help="every candidate writes every frozen input")
    p.add_argument("--inputs", required=True)
    p.add_argument("--only", default="", help="comma-separated candidate labels; the default always runs")
    spending(p)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("score", help="a calibrated judge grades the cards that passed the checks")
    p.add_argument("--judge", default=DEFAULT_JUDGE)
    p.add_argument("--judge-effort", default="")
    spending(p)
    p.set_defaults(func=cmd_score)

    p = sub.add_parser("manifest", help="blind pairs for a person to grade")
    p.add_argument("--challenger", required=True)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--out-dir", required=True)
    p.set_defaults(func=cmd_manifest)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BenchmarkRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

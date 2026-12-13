"""Compare saved v2 and v3 judge answers on the archived held-out labels."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.utils.guess_card_quality import Answer
from scripts.evals.guess_card_quality import (
    agreement_by_question,
    load_gold,
    owner_agreement_from_gold,
)
from scripts.evals.owner_card_ratings import agreement_fraction

Judgments = Mapping[str, Mapping[str, Answer] | None]


@dataclass(frozen=True)
class JudgeRun:
    owner: Judgments
    checker: Judgments


def read_judge_run(path: Path, *, version: str) -> JudgeRun:
    saved = json.loads(path.read_text(encoding="utf-8"))
    if saved["rubric_version"] != version:
        raise ValueError(f"Expected the saved {version} verdicts")

    def answers(group: str) -> Judgments:
        verdicts: dict[str, Mapping[str, Answer] | None] = {}
        for card_id, card in saved[group].items():
            if card is None:
                verdicts[card_id] = None
                continue
            by_question = {}
            for key, value in card.items():
                yes, reason = value["yes"], value["reason"]
                if (
                    (yes is not None and type(yes) is not bool)
                    or (yes is None and version == "guess-card-quality/v2")
                    or not isinstance(reason, str)
                    or not reason.strip()
                ):
                    raise ValueError(f"Invalid saved {version} verdict")
                by_question[key] = Answer(yes, reason)
            verdicts[card_id] = by_question
        return verdicts

    return JudgeRun(owner=answers("owner"), checker=answers("checker"))


def render_comparison(before: JudgeRun, after: JudgeRun) -> str:
    """Use the same held-out owner and Checker labels for both sets of answers."""
    lines = [
        "## Owner held-out taste labels",
        "",
        "| Question | v2 matches owner No | v3 matches owner No | v2 matches owner Yes | v3 matches owner Yes |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    owner_before = owner_agreement_from_gold(before.owner)
    owner_after = owner_agreement_from_gold(after.owner)
    for key, old in owner_before.items():
        new = owner_after[key]
        readings = (
            agreement_fraction(old.agreed_no, old.owner_no),
            agreement_fraction(new.agreed_no, new.owner_no),
            agreement_fraction(old.agreed_yes, old.owner_yes),
            agreement_fraction(new.agreed_yes, new.owner_yes),
        )
        lines.append("| " + " | ".join((key, *readings)) + " |")

    gold = load_gold()
    held_out = {
        case for case, part in gold["split"]["cards"].items() if part == "held_out"
    }
    checker = {
        case: labels
        for case, labels in gold["checker_review"]["labels"].items()
        if case in held_out
    }
    checker_before = agreement_by_question(
        {}, checker, before.checker, held_out=held_out
    )
    checker_after = agreement_by_question({}, checker, after.checker, held_out=held_out)
    lines.extend(
        [
            "",
            "## Checker held-out labels",
            "",
            "| Question | v2 agreement | v3 agreement |",
            "| --- | ---: | ---: |",
        ]
    )
    for key, old_report in checker_before.items():
        old, new = old_report.judge_checker, checker_after[key].judge_checker
        lines.append(
            f"| {key} | {agreement_fraction(old.agreed, old.compared)} "
            f"| {agreement_fraction(new.agreed, new.compared)} |"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args(argv)
    before = read_judge_run(args.before, version="guess-card-quality/v2")
    after = read_judge_run(args.after, version="guess-card-quality/v3")
    print(render_comparison(before, after))


if __name__ == "__main__":
    main()

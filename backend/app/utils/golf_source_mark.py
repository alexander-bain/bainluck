"""Price evidence for the selected winner-field inputs on a golf card."""

from __future__ import annotations

from math import isclose
from typing import Any

from app.utils.source_mark import no_source_mark, quote_source_mark, settled_source_mark


def golfer_price_mark(data: dict[str, Any], displayed: float) -> dict:
    """Bind the original quotes before either stage of field normalization."""
    admitted = data["sources"]
    members = data.get("comparison_members", {})
    if not admitted or members.keys() != admitted.keys():
        return no_source_mark("source_evidence_incomplete")

    mark = quote_source_mark(
        (
            {
                "key": getattr(market, "source", None),
                "probability": getattr(outcome, "current_probability", None),
            }
            for market, outcome in members.values()
        ),
        method="The average of these sources",
    )
    if mark["state"] == "none":
        return mark

    # The golfer's own sources can be scaled before the mean. An exclusive
    # field can also be scaled after the mean. Display rounding happens later.
    scaled_inputs = any(
        not isclose(admitted[key], float(outcome.current_probability), abs_tol=1e-9)
        for key, (_, outcome) in members.items()
    )
    if scaled_inputs:
        mark["method"] = (
            "Average after scaling the individual winner fields"
            if mark["state"] == "blend"
            else "Bain Luck field · source probability scaled across the winner field"
        )
    mean = sum(admitted.values()) / len(admitted)
    if not isclose(mean, displayed, abs_tol=1e-9):
        mark["method"] = (
            mark.get("method", "Bain Luck field")
            + " · scaled with the other golfers to total 100%"
        )
    return mark


def golfer_result_mark(name: str | None, matched_champion: str | None) -> dict:
    if not matched_champion or not name:
        return no_source_mark("result_unknown")
    return settled_source_mark("espn", "Won" if name == matched_champion else "Lost")


def golfer_finish_mark(
    source_probs: dict[str, float] | str | None,
    probability: float | None,
    *,
    observed_at: str | None = None,
    method: str | None = None,
) -> dict:
    """Provenance mark for a multi-finish probability (win, top_5/10/20, make_cut).

    Preserves explicit ``no_source_mark("source_evidence_incomplete")`` whenever
    ``probability`` is ``None`` or no admitted source key is provided (#16769).
    """
    if probability is None or not source_probs:
        return no_source_mark("source_evidence_incomplete")

    if isinstance(source_probs, str):
        key = "datagolf" if source_probs == "datagolf_model" else source_probs
        items = [{"key": key, "probability": probability, "observed_at": observed_at}]
    else:
        items = [
            {
                "key": "datagolf" if k == "datagolf_model" else k,
                "probability": v,
                "observed_at": observed_at,
            }
            for k, v in source_probs.items()
        ]
    return quote_source_mark(
        items,
        method=method or "The average of these sources",
    )

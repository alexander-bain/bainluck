"""Standalone deterministic check for a board of cuts on one measure."""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal

from scripts.cu_reference_evidence_13898 import directional_cut

_SUBJECT = re.compile(r"[^\W\d_]+(?:[ .’'-][^\W\d_]+)*", re.UNICODE)
_BLANK_CUT = re.compile(
    r"\b(at least|at most|more than|less than|above|below|over|under)"
    r"\s+_{2,}(?=\s|[?!.,]|$)"
)


def _market_cut(
    label: str, inherited_cut: str
) -> tuple[tuple[str, str, str, str], Decimal] | None:
    cut = directional_cut(label)
    if cut is not None:
        return cut

    subject, comma, tail = label.partition(",")
    subject = subject.strip()
    if comma and _SUBJECT.fullmatch(subject):
        qualified_cut = directional_cut(tail)
        if qualified_cut is not None and not qualified_cut[0][0]:
            key, value = qualified_cut
            return (subject.casefold(), *key[1:]), value

    return directional_cut(f"{inherited_cut} {label}") if inherited_cut else None


def has_same_measure_cut_ladder(
    outcome_names: Iterable[str | None], *, market_title: str = ""
) -> bool:
    """Require every option to be a distinct cut or duplicate on one directed scale."""
    blanks = _BLANK_CUT.findall(market_title.casefold())
    inherited = blanks[0] if len(blanks) == 1 else ""
    cuts = [_market_cut(name or "", inherited) for name in outcome_names]
    recognized = [cut for cut in cuts if cut is not None]
    if len(recognized) != len(cuts):
        return False
    return (
        len({measure for measure, _ in recognized}) == 1
        and len({value for _, value in recognized}) >= 2
    )

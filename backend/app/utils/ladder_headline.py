"""The rung a cumulative ladder's headline quotes — one rule for every surface.

#9283 gave the `/weather` card this rule; #9531 is its market page, one tap
away, still quoting the loosest rung. Production 2026-09-29 02:49Z,
`/futures/59699693` at 390px:

    Hurricane Polo category?   100%  Category 1 or above

while the `/weather` card that links there read ">99% Category 5 or above".
Polo is a Category 5 storm and all five rungs are priced at 99.5%; the page's
price-leader scan took the first of a five-way tie. So the rule lives here and
both surfaces ask it, rather than the page growing a second copy that drifts.

The rule itself is #9283's, unchanged: walk the priced rungs from the loosest,
keep going while each is still >= 50%, quote the last. The walk stops at the
first rung under 50% rather than jumping to a later rung over it, so an
incoherent ladder (1+ 90%, 2+ 30%, 3+ 60%) is never read as "3+ is likely".
Unpriced rungs take no part. No priced rung >= 50% returns None, and the
caller's ordinary leader stands.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional, Sequence

from app.utils.ladder_monotonicity import DEC, cumulative_outcome_ladder


def ladder_median_row(
    rows: Sequence[Mapping[str, object]],
    *,
    question: Optional[str],
    probability: Callable[[Mapping[str, object]], Optional[float]],
) -> Optional[Mapping[str, object]]:
    """The tightest rung the ladder still calls likely, or None.

    ``rows`` carry ``"name"``; ``probability`` reads a row's 0-1 price (None =
    unpriced). The grammar is `cumulative_outcome_ladder` with dates and the
    question, exactly as the `/weather` card has read it since #9284.
    """
    rows_from_the_top = _priced_loosest_first(rows, question, probability)
    median = _median_index(rows_from_the_top, probability)
    return None if median is None else rows_from_the_top[median]


def _priced_loosest_first(
    rows: Sequence[Mapping[str, object]],
    question: str | None,
    probability: Callable[[Mapping[str, object]], float | None],
) -> list[Mapping[str, object]]:
    """The ladder's priced rungs, or [] when the rows are not one ladder.

    Loosest first: the lowest threshold of an "above" ladder, the latest date of
    a "by" ladder.
    """
    ladder = cumulative_outcome_ladder(rows, dates=True, question=question)
    if ladder is None:
        return []
    rungs, direction = ladder
    priced = [(value, row) for value, row in rungs if probability(row) is not None]
    priced.sort(key=lambda pair: pair[0], reverse=(direction != DEC))
    return [row for _value, row in priced]


def _median_index(
    rungs: Sequence[Mapping[str, object]],
    probability: Callable[[Mapping[str, object]], float | None],
) -> int | None:
    median = None
    for index, row in enumerate(rungs):
        if float(probability(row)) < 0.5:
            break
        median = index
    return median


def ladder_rows_from_the_median(
    rows: Sequence[Mapping[str, object]],
    *,
    question: str | None,
    probability: Callable[[Mapping[str, object]], float | None],
) -> list[Mapping[str, object]]:
    """The median rung and every tighter one, loosest first (#6704).

    For a card that prints the first row it is given: it then leads with the
    rung the market leans on, and not with the loosest one, a near-certainty by
    construction. [] when there is no ladder, or nothing looser to leave out, so
    the caller's own rows stand.
    """
    rungs = _priced_loosest_first(rows, question, probability)
    median = _median_index(rungs, probability)
    return rungs[median:] if median else []


def ladder_outcomes_from_the_median(
    outcomes: Sequence[Any], question: str | None
) -> list[Any]:
    """:func:`ladder_rows_from_the_median` over stored outcomes."""
    return [
        row["outcome"]
        for row in ladder_rows_from_the_median(
            [{"name": o.name, "outcome": o} for o in outcomes],
            question=question,
            probability=lambda row: row["outcome"].current_probability,
        )
    ]


def ladder_headline_outcome_id(
    outcomes: Sequence[Mapping[str, object]],
    question: Optional[str],
) -> Optional[int]:
    """The served outcome a market page's hero should quote instead of its leader.

    ``outcomes`` are the detail payload's served rows (``id``, ``name``, 0-1
    ``probability``). Returns the median rung's id only when it is NOT the row
    the clients already hero — the first row at the top price, unpriced as 0,
    which is the web page's `leader` sort and the unfurl's. Every board whose
    headline is already right therefore serves None and renders byte-identically;
    only the boards quoting a looser rung than the market's answer move.
    """
    median = ladder_median_row(
        outcomes, question=question, probability=lambda row: row.get("probability")
    )
    if median is None:
        return None
    leader = max(outcomes, key=lambda row: row.get("probability") or 0.0)
    if median is leader:
        return None
    return median.get("id")

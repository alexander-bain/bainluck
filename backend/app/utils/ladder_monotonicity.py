"""The nested ladder as ONE priced object, generalized past Over/Under.

WHAT THIS ADDS TO :mod:`app.utils.ladder_coherence`, and why it is a second
module rather than an edit to that one.

``ladder_coherence`` proves one law on one grammar: a Polymarket ``O/U`` total
over one game, rungs one unit apart, Over price strictly falling. That law is
airtight *because* of its grammar — half-integer lines over a discrete total
guarantee a real outcome between two rungs, which is what buys strictness — and
it is unusable anywhere else, because it hard-codes the literal token ``O/U``
and a fixed adjacency step of exactly one.

The same *shape* is everywhere else in the book under different words::

    P(revenue above $10.5B)  >=  P(revenue above $11.5B)
    P(released by June 5)    <=  P(released by June 12)
    P(cases >= 2400)         >=  P(cases >= 2450)

Each is a nested family: one rung's event CONTAINS the next one's. Containment
is the whole argument, and it needs no model, no book and no outcome. This
module is that law, and it carries three deliberate weakenings relative to the
O/U one, each of which is a measurement rather than a convenience.

**ONE — ADJACENCY IS CONSECUTIVE-IN-SORTED-ORDER, NOT A FIXED STEP.** O/U could
say "one unit apart" because a total moves in goals. Threshold ladders step in
whatever the desk chose ($1.0T, $1.2T, $1.4T ... but also $172.5B) and date
ladders step irregularly (June 5, 12, 19, 26, 30, July 31). There is no step to
fix, so the general adjacency is "the next rung up that exists". Containment
holds between ANY two rungs of a nested family, so comparing consecutive ones
loses no violation: if the sequence is out of order anywhere, some consecutive
pair is out of order.

**TWO — THE LAW IS NON-STRICT, SO EQUALITY IS NOT A VIOLATION.** This is the
weakening that matters and it is the one most likely to be misquoted. O/U gets
strictness free: two rungs one goal apart cannot carry the same probability, so
an exactly-equal pair is an arithmetic contradiction, and that shape was the
LARGEST single class it condemned (250 of 631 pairs). Here the rungs can be a
day apart or $25M apart on a quantity that may have no mass in between, so
equality is consistent with the law and is not condemned. It is counted and
reported separately as ``flat_pairs``, because a long run of identical prices is
still the signature of a templated ladder — it is simply not a *proof*, and
ruling 083's clause applies: a guard that cannot tell two cases apart is given
evidence, not a wider band. **Anyone porting the O/U result here should expect
to condemn less, and the reason is this paragraph, not a weaker search.**

**THREE — DIRECTION IS PART OF THE FAMILY KEY.** The law has a sign, so two
rungs pointing opposite ways are not comparable and must never share a family.
This is not hypothetical. Measured on ``polymarket/tech`` (see below), the
valuation ladders publish a HIGH leg and a LOW leg under names that differ ONLY
in the direction marker::

    Will OpenAI's valuation hit (HIGH) $1.0T by December 31?
    Will OpenAI's valuation hit  (LOW) $500B by December 31?

Blanking the rung span collapses both to ``will openai's valuation <rung> by
december 31?``. With direction outside the key, **13 families** merged a
descending ladder into an ascending one, and applying either sign would have
manufactured violations across the whole merged family. That is the esports
key-collapse failure of ``ladder_coherence.read_ladders`` in a new costume, and
it is guarded the same way: by making the key finer, never by loosening the law.

TWO SITES, because the rung token lives in two different places.

``NAME`` site — each rung is its own market and the rung is in the market name;
the price is the YES leg. This is the cross-market ladder the directive named.

``OUTCOME`` site — the whole ladder is inside ONE market's outcome list, as bare
``2400+`` / ``2450+`` thresholds. It has no key-collapse hazard at all, because
the market id IS the family. It also carries a hard discriminator that must not
be skipped: a ``quantity`` market's outcomes are USUALLY mutually exclusive
brackets, and monotonicity is FALSE for those::

    113766  How many SpaceX Starship launches reach space in 2026?
            <5  0.215 | 5-6 0.305 | 7-8 0.100 | 9-10 0.220 | ... | >16 0.072

Those brackets partition; they do not nest, and they are supposed to sum to one
rather than fall. So the outcome site fires ONLY when EVERY outcome of the
market parses as a bare ``X+`` threshold — a range, a ``<5``, an ``or less`` or
any non-numeric leg disqualifies the whole market. Measured on
``polymarket/tech``: **21 quantity markets are all-plus, 84 carry a ``+`` leg
but are mixed** and are therefore left alone. Failing toward "not a ladder" is
the same fail-safe direction ``ladder_coherence`` takes with ambiguous keys.

⚠️ EVERY NUMBER IN THIS DOCSTRING IS MEASURED ON ``polymarket/tech`` by
``artifacts/cal-p133/ladder-monotonicity-census.py``, whose JSON output is
committed beside it. Two parser defects were found by that census and both are
guarded by name in ``backend/tests/test_ladder_monotonicity.py``:

* ``at least 2000 measles cases`` parsed the ``m`` of "measles" as a MEGA scale
  suffix and read 2,000 as 2e9, and simultaneously corrupted the family key to
  ``<rung> easles cases``. The scale suffix now has to end on a word boundary.
* ``Will Anthropic provide Mythos to the US government by April 30, 2026?``
  matched ``over`` inside "g-over-nment" and then bound it to the ``30`` of
  "April 30", inventing a threshold rung on a pure date market. Direction words
  are now boundary-anchored and the number must follow immediately.

Both were caught only because the ambiguity census PRINTS the families it
refuses instead of silently dropping them. A parser that reports what it could
not place is how a grammar gets debugged (gotcha #53).

WHAT THIS MODULE DOES NOT DO. It writes nothing (gotcha #21). It is not a fifth
ECE either — callers needing one use :func:`app.utils.ladder_coherence.cell_ece_pp`,
which delegates to :mod:`app.utils.calibration_ece`.

**THE LEAKAGE LINE, AND IT RUNS THROUGH THE MIDDLE OF THIS FILE.** Everything up
to the CAL-P134 section is a function of names and prices only: the predicate
cannot be fitted to ``is_winner``, so a holdout there tests stability rather
than leakage. :func:`truth_reversals` and :func:`outcome_ladder_report` DO read
the outcome, deliberately, and a rule built on them is a truth-ELIGIBILITY
finding rather than a leakage-free exclusion — the distinction is argued at
:func:`truth_reversals` and must travel with any number quoted from it.
"""

from __future__ import annotations

from functools import lru_cache
import re
from typing import Iterable, Mapping, Sequence

#: A ladder whose price must NOT RISE as the rung value rises. "above $X",
#: "at least X", the HIGH leg of a valuation pair, and a bare ``X+`` bracket.
DEC = "dec"

#: A ladder whose price must NOT FALL as the rung value rises. "by <date>"
#: (later dates contain earlier ones), "below $X", the LOW leg of a pair.
INC = "inc"

#: Multiplier for a magnitude suffix. ``bn`` is listed before the single
#: letters in the pattern below so the two-character form wins the alternation.
SCALE = {"k": 1e3, "m": 1e6, "b": 1e9, "t": 1e12, "bn": 1e9}

_MONTHS = {m[:3]: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}

#: Direction words. ``(?<![a-z])``/``(?![a-z])`` rather than ``\b`` because the
#: failure this guards is a direction word found INSIDE another word —
#: "g(over)nment" — and a bare ``\b`` on an alternation whose branches end in
#: punctuation (``(HIGH)``) does not apply uniformly. Stated as an explicit
#: lookaround so the guard is visible at the site it protects.
_UP_WORDS = (r"(?<![a-z])(?:above|over|at least|more than|greater than|"
             r"exceeds?|reaches?|hits?)(?![a-z])|hit \(HIGH\)|\(HIGH\)")
_DOWN_WORDS = (r"(?<![a-z])(?:below|under|at most|less than|fewer than|"
               r"no more than)(?![a-z])|hit \(LOW\)|\(LOW\)")

#: A magnitude. The trailing ``\b`` on the unit is load-bearing: without it the
#: ``m`` of "measles" is consumed as MEGA and 2,000 reads as 2,000,000,000.
_NUM = (r"\s*\$?\s*(?P<val>\d[\d,]*(?:\.\d+)?)\s?(?P<unit>bn|[kmbt])?\b%?")

#: The number must follow the direction word IMMEDIATELY (only whitespace and a
#: currency mark between). Allowing slop is what let "government" bind to the
#: "30" of "April 30" three words later.
THRESHOLD_RE = re.compile(rf"(?P<word>{_UP_WORDS}|{_DOWN_WORDS}){_NUM}", re.I)

_DOWN_ONLY_RE = re.compile(rf"^(?:{_DOWN_WORDS})$", re.I)

#: The two-sided ``O/U`` line, written as ONE token. Polymarket's sports book
#: names a total this way — ``Trujillanos FC vs. Monagas SC: O/U 3.5``,
#: ``Map 1 Total Rounds: Over/Under 24.5`` — and prices it with ``Over`` and
#: ``Under`` legs rather than a ``Yes`` leg.
#:
#: 🔴 THIS PATTERN EXISTS TO FIX A SIGN INVERSION, NOT TO ADD COVERAGE. Measured
#: by ``artifacts/cal-p135/polymarket-name-ladder-census.py``: on 19,766
#: ``polymarket/esports`` names, :data:`THRESHOLD_RE` already matched — but it
#: matched the ``Under`` half of the compound, because ``_NUM`` permits only
#: whitespace between the direction word and the number, so the ``Over`` (with
#: a ``/`` after it) cannot bind and the ``Under`` (adjacent to the number) can.
#: The very tightness that stops "g-over-nment" binding to "April 30" is what
#: picks the WRONG HALF of "Over/Under". The resulting rung was filed as
#: ``inc`` — the exact inverse of the truth, since the Over price FALLS as the
#: line rises — under a key that had silently swallowed the word ``Over``
#: (``map 1 total rounds: over/ <RUNG>``).
#:
#: That inversion is latent rather than live: the ``duplicate_values`` guard
#: currently marks nearly every such family ambiguous, so only 2 families were
#: condemned. It detonates the moment a caller scopes the family key to a real
#: event identity, which is the obvious next fix — measured, that turns 2
#: condemned families into 1,296, and they are the ladders behaving CORRECTLY.
#: Anyone adding an identity-scoped key must land this pattern with it.
OVER_UNDER_RE = re.compile(
    rf"(?<![a-z])(?:o\s*/\s*u|over\s*/\s*under){_NUM}", re.I)

#: ``by <Month> <day>[, <year>]`` or ``by <year>``. A bare year is pinned to its
#: last day so it sorts after every dated rung inside it.
BY_DATE_RE = re.compile(
    r"\bby\s+(?:"
    r"(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+"
    r"(?P<day>\d{1,2})(?:,\s*(?P<yr>\d{4}))?"
    r"|(?P<bare>\d{4})"
    r")", re.I)

#: The outcome-site rung: a bare magnitude with a trailing ``+`` and NOTHING
#: else. Anchored at both ends on purpose — ``2400-2450+`` must not parse.
PLUS_BRACKET_RE = re.compile(
    r"^\s*\$?\s*(?P<val>\d[\d,]*(?:\.\d+)?)\s?(?P<unit>bn|[kmbt])?\s*\+\s*$", re.I)

#: A date with no explicit year is read as this year. Every rung of a family
#: gets the same default, so an undated family still sorts correctly; a family
#: that MIXES dated and undated rungs across a year boundary is the known limit
#: of this default and is why :func:`ladder_report` publishes ``assumed_year``.
DEFAULT_YEAR = 2026

LADDER_MONOTONICITY_RULE_TEXT = (
    "A nested ladder is a single priced object: where one rung's event contains "
    "the next one's, the published prices must be ordered the same way — "
    "non-increasing in the threshold for an 'above X' family, non-decreasing in "
    "the date for a 'by D' family. A family carrying a strict reversal between "
    "consecutive rungs was not priced against itself, so EVERY rung of that "
    "family is excluded from the published curve — the family is the unit, not "
    "the rung (ruling 111). Equality is NOT a reversal here, unlike the O/U "
    "rule: these rungs can sit arbitrarily close together, so a flat pair is "
    "consistent with the law and is reported as evidence rather than condemned. "
    "A family of one rung is never condemned (ruling 105), and a family whose "
    "key demonstrably groups two ladders is KEPT, not condemned. Read-side "
    "only; never mutates is_winner or calibration_probability."
)


# ---------------------------------------------------------------------------
# Rung grammars. Each returns ``(span, value, direction)`` or ``None``.
# ---------------------------------------------------------------------------

def _magnitude(val: str, unit: str | None) -> float:
    out = float(val.replace(",", ""))
    if unit:
        out *= SCALE[unit.lower()]
    return out


def parse_threshold(text: str | None) -> tuple[tuple[int, int], float, str] | None:
    """A ``above/at least/below X`` rung, or ``None``.

    The direction comes from the word, never from the number, and never from
    the surrounding sentence: "hit (LOW) $15B" is an ascending rung even though
    "hit" reads like an upward verb, because the parenthesised marker is what
    Polymarket uses to name the leg.
    """
    if not text:
        return None
    m = THRESHOLD_RE.search(text)
    if not m:
        return None
    direction = INC if _DOWN_ONLY_RE.match(m.group("word")) else DEC
    return m.span(), _magnitude(m.group("val"), m.group("unit")), direction


def parse_over_under(text: str | None) -> tuple[tuple[int, int], float, str] | None:
    """An ``O/U 3.5`` line as a DESCENDING rung, or ``None``.

    Descending is not a convention, it is the containment argument: the priced
    side of an over/under line is the OVER side, and "total over 4.5" is
    contained in "total over 3.5", so the Over price can only fall as the line
    rises. The sign therefore belongs to the compound token and is fixed here
    rather than read off a direction word — which is the whole point, because
    the direction word this compound presents LAST is ``Under``.

    The span covers the entire ``O/U <line>`` token, not just the number, so
    :func:`blanked_key` blanks the whole line and two rungs of one total agree
    on a family key. Blanking only the number would leave ``over/`` in the key,
    which is how the defect this function replaces stayed readable-looking.
    """
    if not text:
        return None
    m = OVER_UNDER_RE.search(text)
    if not m:
        return None
    return m.span(), _magnitude(m.group("val"), m.group("unit")), DEC


def parse_by_date(text: str | None) -> tuple[tuple[int, int], float, str] | None:
    """A ``by <date>`` rung as a sortable ``YYYYMMDD``, or ``None``.

    Always ascending: "by June 12" contains "by June 5", so its probability can
    only be greater or equal. The value is an integer-valued float rather than a
    ``date`` so every grammar in this module hands the comparison layer the same
    type and the sort never has to branch on which parser produced a rung.
    """
    if not text:
        return None
    m = BY_DATE_RE.search(text)
    if not m:
        return None
    if m.group("bare"):
        return m.span(), float(m.group("bare")) * 10000 + 1231, INC
    value = (int(m.group("yr") or DEFAULT_YEAR) * 10000
             + _MONTHS[m.group("mon").lower()[:3]] * 100
             + int(m.group("day")))
    return m.span(), float(value), INC


def parse_plus_bracket(text: str | None) -> tuple[tuple[int, int], float, str] | None:
    """A bare ``2400+`` outcome-site rung, or ``None``. Always descending."""
    if not text:
        return None
    m = PLUS_BRACKET_RE.match(text)
    if not m:
        return None
    return m.span(), _magnitude(m.group("val"), m.group("unit")), DEC


#: The NAME-site grammars, in the order they are tried. A name may satisfy both
#: — "hit (HIGH) $210B by June 30" is a rung of a threshold ladder AND a rung of
#: a date ladder — and :func:`name_rungs` deliberately returns both.
NAME_GRAMMARS = (parse_over_under, parse_threshold, parse_by_date)


def blanked_key(name: str, span: tuple[int, int]) -> str:
    """The family a rung belongs to: its text with THAT rung span replaced.

    Replaced rather than deleted, and only the ONE span, which is what makes a
    two-dimensional family work. "Will Stripe's valuation hit (HIGH) $210B by
    June 30?" belongs to a threshold family (June 30 stays literal in the key)
    and to a date family ($210B stays literal). Deleting both at once would
    merge every rung of the grid into one family and compare a rung against one
    that varies on the other axis.
    """
    stripped = name[:span[0]] + " <RUNG> " + name[span[1]:]
    return " ".join(stripped.split()).strip(" :-").casefold()


def name_rungs(name: str | None) -> list[tuple[tuple[str, str], float]]:
    """Every ``((family_key, direction), value)`` this market name contributes.

    Direction is inside the key rather than beside it because the law has a
    sign — see weakening THREE in the module docstring, and the 13 valuation
    families it was measured on.
    """
    if not name:
        return []
    parses = []
    for grammar in NAME_GRAMMARS:
        parsed = grammar(name)
        if parsed is not None:
            parses.append(parsed)

    # A COMPOUND TOKEN OWNS ITS NUMBER. Where one grammar's span strictly
    # contains another's, the inner parse is a fragment of the outer one and is
    # dropped. This is what stops "Over/Under 24.5" yielding BOTH a descending
    # O/U rung and the ascending "Under 24.5" rung that THRESHOLD_RE finds
    # inside it — two families, opposite signs, from one line, one of them
    # wrong. Containment rather than overlap is deliberate: the two-dimensional
    # valuation grid ("hit (HIGH) $210B by June 30") produces DISJOINT spans and
    # must keep contributing to both its threshold and its date family.
    out: list[tuple[tuple[str, str], float]] = []
    for span, value, direction in parses:
        if any(other[0] <= span[0] and span[1] <= other[1] and other != span
               for other, _, _ in parses):
            continue
        out.append(((blanked_key(name, span), direction), value))
    return out


# ---------------------------------------------------------------------------
# The law.
# ---------------------------------------------------------------------------

def monotonicity_violations(
    rungs: Mapping[float, float], direction: str,
) -> list[tuple[float, float, float, float]]:
    """Every consecutive pair whose price is ordered the WRONG way. Evidence.

    ``rungs`` maps rung value -> price. Returns ``(low_value, low_price,
    high_value, high_price)`` for each consecutive pair, in ascending value
    order, that STRICTLY contradicts ``direction``. A list rather than a count,
    because a cert has to be able to name the pair it is arguing about — the
    same reason ``ladder_coherence.adjacent_violations`` returns one.

    Equality never appears here. That is the documented weakening, not an
    oversight: see :func:`flat_pairs`, which is where a caller looks for it.
    """
    if direction not in (DEC, INC):
        raise ValueError(f"direction must be {DEC!r} or {INC!r}, got {direction!r}")
    ordered = sorted(v for v, p in rungs.items() if p is not None)
    out: list[tuple[float, float, float, float]] = []
    for low, high in zip(ordered, ordered[1:]):
        low_p, high_p = float(rungs[low]), float(rungs[high])
        broken = high_p > low_p if direction == DEC else high_p < low_p
        if broken:
            out.append((low, low_p, high, high_p))
    return out


def flat_pairs(
    rungs: Mapping[float, float],
) -> list[tuple[float, float, float, float]]:
    """Consecutive pairs carrying the SAME price, in ascending value order.

    Reported and never condemned. On the O/U grammar an equal pair is an
    arithmetic contradiction and was the single largest violating shape; here
    two rungs can be a day or a rounding step apart, so an equal pair is
    consistent with the law. It is still the signature of a templated ladder,
    so it is surfaced as its own count and left for a rule design to argue
    about with evidence in hand.
    """
    ordered = sorted(v for v, p in rungs.items() if p is not None)
    return [(low, float(rungs[low]), high, float(rungs[high]))
            for low, high in zip(ordered, ordered[1:])
            if float(rungs[low]) == float(rungs[high])]


def ladder_is_incoherent(rungs: Mapping[float, float], direction: str) -> bool:
    """True when this family carries at least one strict reversal.

    A family of one rung is never incoherent. Stated as its own early return
    rather than left to fall out of the loop, because "no pairs, so no
    violations" and "deliberately exempt" are the same answer for opposite
    reasons and a reader is entitled to see which one is meant (gotcha #53).
    """
    if len(rungs) < 2:
        return False
    return bool(monotonicity_violations(rungs, direction))


# ---------------------------------------------------------------------------
# The NAME site: one market per rung.
# ---------------------------------------------------------------------------

#: CAL-P136. The PRICE site, and it is a separate blindness from the grammar.
#:
#: Every caller of this module so far has priced a rung with a leg literally
#: named ``yes`` — that is what ``MONO_ROWS_SQL`` selects, and a market with no
#: such leg gets a NULL price and is dropped before any grammar runs. Polymarket's
#: two-sided totals book has no ``yes`` leg at all: it prices ``Over`` and
#: ``Under``. Measured by CAL-P135, ``polymarket/baseball`` has ZERO O/U-named
#: markets with a yes leg and ``polymarket/soccer`` has two, so on those cells
#: the grammar fix landed by CAL-P135 buys nothing on its own.
#:
#: 🔴 THE LEG IS NOT INTERCHANGEABLE WITH THE PROPOSITION. ``Over`` and ``Under``
#: price OPPOSITE claims, so substituting the wrong one inverts the law's sign
#: exactly as reading the ``Under`` half of the compound did (see
#: :data:`OVER_UNDER_RE`). The substitution below is therefore deliberately
#: narrow and REFUSES rather than guesses:
#:
#:   * a ``yes`` leg always wins — it is what every existing measurement used,
#:     and changing that would silently re-base the shipped cells;
#:   * ``over`` substitutes ONLY on a market that carries BOTH an ``over`` and an
#:     ``under`` leg (proof of the two-sided pair shape, rather than a market
#:     that merely happens to own an outcome called "over") AND whose name parses
#:     as the :func:`parse_over_under` compound, whose direction is fixed at
#:     :data:`DEC` by containment rather than read off a word;
#:   * every other shape yields no price and a REASON, which callers count.
#:
#: The reason codes exist because of lesson 22: a refusal that is not counted is
#: indistinguishable from a clean cell.
YES_LEG, OVER_LEG, UNDER_LEG = "yes_price", "over_price", "under_price"

#: Where :func:`ladder_report` parks the price it resolved, when it was asked to
#: resolve one. Private, and named so it cannot collide with a caller's column.
_RESOLVED_PRICE = "_resolved_price"


def proposition_price(
    row: Mapping[str, object],
    *,
    name_key: str = "name",
    yes_key: str = YES_LEG,
    over_key: str = OVER_LEG,
    under_key: str = UNDER_LEG,
) -> tuple[float | None, str]:
    """``(price, reason)`` for the proposition this market's NAME asserts.

    ``reason`` is ``"yes"`` or ``"over"`` when a price was found, and otherwise
    names the refusal: ``"no_name"``, ``"no_leg"`` (neither a yes nor a complete
    over/under pair), ``"half_pair"`` (an over or under leg without its twin,
    which is not the two-sided shape and may be a one-sided ask placeholder), or
    ``"not_ou_named"`` (a genuine two-sided pair whose name this module's
    grammars do not read as an O/U compound, so which side is being asserted is
    unknown).

    Never raises on a missing key: a caller pulling only a yes leg gets exactly
    the behaviour it had before this function existed.
    """
    name = row.get(name_key)
    if not isinstance(name, str) or not name:
        return None, "no_name"
    yes = row.get(yes_key)
    if yes is not None:
        return float(yes), "yes"
    over, under = row.get(over_key), row.get(under_key)
    if over is None and under is None:
        return None, "no_leg"
    if over is None or under is None:
        return None, "half_pair"
    if parse_over_under(name) is None:
        return None, "not_ou_named"
    return float(over), "over"


#: Separates the identity context from the blanked name inside a family key.
#: A unit separator rather than a printable character so it can never occur in
#: a market name and accidentally merge or split a family.
CONTEXT_SEP = "\x1f"


def scoped_key(context: object, blanked: str) -> str:
    """The family-key string, optionally scoped to an identity.

    ``None`` context returns the bare blanked name, so a caller that does not
    supply an identity gets byte-identical keys to every measurement taken
    before CAL-P136.
    """
    if context is None:
        return blanked
    return f"{context}{CONTEXT_SEP}{blanked}"


def read_name_ladders(
    rows: Iterable[Mapping[str, object]],
    *,
    name_key: str = "name",
    price_key: str = "yes_price",
    id_key: str = "market_id",
    context_key: str | None = None,
) -> dict[tuple[str, str], dict]:
    """Group rung markets into families, and record where the grouping is UNSAFE.

    Returns ``(key, direction) -> {"rungs": {value: price}, "duplicate_values":
    {value: count}, "member_ids": [...], "rows": n}``.

    ``duplicate_values`` is the load-bearing output, for the reason
    ``ladder_coherence.read_ladders`` gives: two rows on the same (family,
    value) is proof that the key is not identifying a single ladder, never that
    the ladder is bad. Measured on ``polymarket/tech`` it fires on 11 families,
    and every one is a genuine re-listing of the same question under a second
    market id ("AWS service disrupted by March 31?" exists three times), which
    is exactly the case where condemning would be wrong.

    ``context_key`` names a row column holding an IDENTITY, and when given, the
    family key is scoped to it (:func:`scoped_key`). This is the fix for the
    hazard the module docstring has always named and CAL-P135 finally measured:
    a Polymarket sub-market's name is frequently context-free ("Games Total: O/U
    2.5"), so ``blanked_key`` alone collapses unrelated matches into one family
    — largest measured, 5,811 markets across 409 events. Scoping the key is NOT
    merely a refinement of the census; it changes which families are
    condemnable, because ``duplicate_values`` was the only thing standing
    between that collapse and a rule that deletes rows.

    🔴 SCOPING THE KEY REQUIRES THE :data:`OVER_UNDER_RE` SIGN FIX. Under the
    pre-CAL-P135 grammar the compound's ``Under`` half bound and the family was
    filed ``inc``, the exact inverse of the truth; the collapse was the only
    reason that inversion stayed latent. CAL-P135 measured what scoping the key
    without the sign fix would do: 2 condemned families become 1,296, and they
    are the ladders behaving CORRECTLY. The two land together or not at all.

    Left ``None``, every key is byte-identical to the pre-CAL-P136 behaviour.
    """
    ladders: dict[tuple[str, str], dict] = {}
    for row in rows:
        name = row.get(name_key)
        price = row.get(price_key)
        if not isinstance(name, str) or price is None:
            continue
        context = row.get(context_key) if context_key is not None else None
        for (blanked, direction), value in name_rungs(name):
            key = (scoped_key(context, blanked), direction)
            slot = ladders.setdefault(
                key, {"rungs": {}, "duplicate_values": {}, "member_ids": [], "rows": 0})
            slot["rows"] += 1
            slot["member_ids"].append(row.get(id_key))
            rung = round(float(value), 6)
            if rung in slot["rungs"]:
                slot["duplicate_values"][rung] = slot["duplicate_values"].get(rung, 1) + 1
                continue
            slot["rungs"][rung] = float(price)
    return ladders


# ---------------------------------------------------------------------------
# The OUTCOME site: one market holding the whole ladder.
# ---------------------------------------------------------------------------

def outcome_ladder(
    outcomes: Sequence[Mapping[str, object]],
    *,
    name_key: str = "name",
    price_key: str = "price",
) -> dict[float, float] | None:
    """The market's rungs when its outcome list is a CUMULATIVE ladder, else None.

    The discriminator, and it is the whole safety argument for this site: a
    market qualifies only when it has at least two outcomes and EVERY ONE of
    them parses as a bare ``X+`` threshold. A range leg (``5-6``), a tail leg
    (``<5``, ``>16``), an ``or less``, a ``Yes``/``No`` or any prose leg
    disqualifies the market outright.

    That strictness is not fussiness. A ``quantity`` market's outcomes are
    usually mutually exclusive BRACKETS, which partition rather than nest and
    are supposed to sum to one rather than fall; applying a monotonicity law to
    them would condemn a correctly priced market. Measured on
    ``polymarket/tech``: 21 markets are all-plus and 84 carry a ``+`` leg
    alongside something else and are left alone.

    A rung with no price does not disqualify the market — it simply takes no
    part, the same way a priceless rung does at the name site. A DUPLICATE rung
    value does disqualify it, because that is the outcome-site form of a key
    that groups two ladders.
    """
    if len(outcomes) < 2:
        return None
    rungs: dict[float, float] = {}
    for row in outcomes:
        name = row.get(name_key)
        parsed = parse_plus_bracket(name if isinstance(name, str) else None)
        if parsed is None:
            return None
        _, value, _ = parsed
        price = row.get(price_key)
        if price is None:
            continue
        rung = round(float(value), 6)
        if rung in rungs:
            return None
        rungs[rung] = float(price)
    return rungs if len(rungs) >= 2 else None


# ---------------------------------------------------------------------------
# The verdict, and the census that has to be printed alongside it.
# ---------------------------------------------------------------------------

def ambiguous_families(ladders: Mapping[tuple[str, str], Mapping]) -> set:
    """Families whose key demonstrably groups more than one ladder."""
    return {key for key, v in ladders.items() if v["duplicate_values"]}


def condemned_families(ladders: Mapping[tuple[str, str], Mapping]) -> set:
    """The family keys to exclude. Ambiguous families are KEPT, never condemned.

    This rule deletes rows from the published curve, so where its own premise —
    "these rungs are one ladder" — is disproven by a duplicate value, it fails
    toward keeping them. ``ladder_coherence`` found that guard the hard way,
    when a key collapsed 231 esports markets into one family and a
    fail-toward-condemning rule would have deleted a cell it has no business
    touching.
    """
    ambiguous = ambiguous_families(ladders)
    return {key for key, v in ladders.items()
            if key not in ambiguous
            and ladder_is_incoherent(v["rungs"], key[1])}


def ladder_report(
    rows: Iterable[Mapping[str, object]],
    *,
    name_key: str = "name",
    price_key: str | None = "yes_price",
    id_key: str = "market_id",
    context_key: str | None = None,
) -> dict:
    """The NAME site end to end: id partition plus the census that produced it.

    Returns ``drop`` / ``ambiguous`` / ``coherent`` id sets and a ``census``.
    The three sets are disjoint by construction and a market that contributes
    rungs to two families (the two-dimensional valuation grid) is condemned if
    EITHER family is condemned — a market priced inconsistently against its own
    date ladder is not rescued by being consistent against its threshold ladder.

    ``census`` is printed rather than summarised by callers, because a run where
    the ambiguity guard swallowed the population would otherwise look
    identical to a run where the rule found nothing (gotcha #53).

    ``context_key`` is forwarded to :func:`read_name_ladders` and is applied
    again when this function re-derives each row's keys, so the partition and
    the family census are always built from the SAME key. Deriving them from
    two different keys is the shape of bug that makes a census reconcile
    against nothing.

    ``price_key=None`` selects the price with :func:`proposition_price` instead
    of reading one fixed column, which is how a caller reaches a book that is
    not priced with a ``yes`` leg. The refusal tally lands in the census as
    ``price_legs`` — where a reader sees it next to the verdict, because a cell
    whose whole population was refused at the price site reads exactly like a
    clean cell otherwise (lesson 22).
    """
    rows = [dict(r) for r in rows]
    price_legs: dict[str, int] = {}
    if price_key is None:
        price_key = _RESOLVED_PRICE
        for row in rows:
            price, reason = proposition_price(row, name_key=name_key)
            price_legs[reason] = price_legs.get(reason, 0) + 1
            row[_RESOLVED_PRICE] = price
    ladders = read_name_ladders(
        rows, name_key=name_key, price_key=price_key, id_key=id_key,
        context_key=context_key)
    ambiguous = ambiguous_families(ladders)
    condemned = condemned_families(ladders)

    drop: set = set()
    amb_ids: set = set()
    coherent: set = set()
    for row in rows:
        name = row.get(name_key)
        if not isinstance(name, str) or row.get(price_key) is None:
            continue
        context = row.get(context_key) if context_key is not None else None
        keys = [(scoped_key(context, blanked), direction)
                for (blanked, direction), _ in name_rungs(name)]
        keys = [k for k in keys if len(ladders.get(k, {}).get("rungs", {})) >= 2]
        if not keys:
            continue
        mid = row.get(id_key)
        if any(k in condemned for k in keys):
            drop.add(mid)
        elif any(k in ambiguous for k in keys):
            amb_ids.add(mid)
        else:
            coherent.add(mid)
    # A market condemned by one family must not also appear as merely ambiguous
    # or coherent via another; the strongest verdict wins and the sets stay
    # disjoint so a caller can size them by addition.
    amb_ids -= drop
    coherent -= drop | amb_ids

    multi = {k: v for k, v in ladders.items() if len(v["rungs"]) >= 2}
    violations = sum(len(monotonicity_violations(v["rungs"], k[1]))
                     for k, v in multi.items() if k not in ambiguous)
    flats = sum(len(flat_pairs(v["rungs"])) for k, v in multi.items()
                if k not in ambiguous)
    # Scoped to multi-rung families so it can be reconciled against
    # ``markets_ambiguous``. A family whose ONLY rung value is duplicated has no
    # pair to test, so it is untestable rather than ambiguous, and its markets
    # appear in none of the three id sets — counting it here would make the
    # family census and the market census disagree for no reason a reader could
    # discover (gotcha #53).
    return {
        "drop": drop,
        "ambiguous": amb_ids,
        "coherent": coherent,
        "census": {
            "rows_scanned": len(rows),
            "families": len(ladders),
            "families_singleton": len(ladders) - len(multi),
            "families_multi_rung": len(multi),
            "families_ambiguous": len(ambiguous & set(multi)),
            "families_untestable_duplicate_only": len(ambiguous - set(multi)),
            "families_condemned": len(condemned),
            "violating_pairs": violations,
            "flat_pairs": flats,
            "markets_drop": len(drop),
            "markets_ambiguous": len(amb_ids),
            "markets_coherent": len(coherent),
            "assumed_year": DEFAULT_YEAR,
            "price_legs": price_legs,
            "context_scoped": context_key is not None,
        },
    }


# ---------------------------------------------------------------------------
# CAL-P134 — the OUTCOME site as Kalshi actually writes it, and the TRUTH law.
# ---------------------------------------------------------------------------
#
# WHY THIS SECTION EXISTS. Everything above was measured on Polymarket, where a
# ladder rung is a market and the price is its YES leg. Folding ``--by mono``
# over ``kalshi/economics`` — the cell where threshold ladders were most certain
# to live — returned 46 families and one condemned pair, which reads as an
# all-clear and is nothing of the kind. Kalshi does not write ``2400+`` and
# mostly does not put the rung in the market name at all. It writes the whole
# ladder inside one market's outcome list, in three shapes::
#
#     Above 410M          above $68.25          7,175 or above
#
# 4,621 of the 7,590 markets in that cell are all-cumulative in exactly this
# sense. :func:`parse_plus_bracket` refuses every one of them, and the
# ``MONO_ROWS_SQL`` pre-pass cannot even see them, because they have no leg
# named ``yes``. The instrument reported its own blindness as a clean cell
# (gotcha #53).
#
# The safety argument of :func:`outcome_ladder` is unchanged and is what makes
# this extension legal: a market qualifies only when EVERY leg parses as a
# cumulative threshold pointing the SAME WAY. A ``quantity`` market's legs are
# usually mutually exclusive brackets (``<5``, ``5-6``, ``>16``) which partition
# rather than nest, and a mixed or opposite-signed leg disqualifies the market
# outright rather than widening the law.

# --- #5777 — the UNIT WORD, on either side of the number. -------------------
#
# Both patterns below pinned the number to an END of the string, and a venue
# does not write it that way. Three live shapes were refused outright, each for
# a different reason, and the all-legs discriminator in
# :func:`cumulative_outcome_ladder` then disqualified the whole market on the
# first of them — so the ladder guards never saw the family at all and reported
# the silence as health (the same blindness as CAL-P134 above, one layer in):
#
#     Above 600,000 bales     the unit word TRAILS the number  (PRE)
#     Category 3 or above     the label word LEADS   the number (POST, ×33)
#     26°C or below           a unit SYMBOL is glued to the digits (POST)
#
# An AFFIX is that inert text. It is liberal on purpose — an allowlist of units
# is a census that goes stale the first time a venue lists a new commodity —
# and it is made safe by what :func:`_affix_is_inert` REFUSES rather than by
# what the pattern admits, so the refusals are readable and testable on their
# own. The safety argument of the section above is untouched: a leg that fails
# here still disqualifies its whole market.
_AFFIX = r"(?:\s*°[A-Za-z]|\s*(?<![A-Za-z])[A-Za-z][A-Za-z.\-]*+){0,3}"

#: What an affix may never contain. The direction words come from the SAME
#: constants the grammar is built from, so widening those cannot silently widen
#: this. ``or``/``to``/``and``/``through`` keep a two-sided or RANGE leg from
#: reading as one rung with a tail; the spelled magnitudes are refused because
#: `_NUM` knows only the letter suffixes (``410M``), so "Above 3 billion" would
#: otherwise parse as **3.0** — a rung wrong by 1e9 inside a law whose whole
#: job is comparing rung values. Refusing it leaves that shape exactly where it
#: is today (unparsed); reading it wrong would be new damage.
_AFFIX_REFUSE_RE = re.compile(
    rf"{_UP_WORDS}|{_DOWN_WORDS}"
    r"|(?<![a-z])(?:or|to|and|through|thousand|million|billion|trillion)(?![a-z])",
    re.I)


def _affix_is_inert(affix: str | None) -> bool:
    """True when an affix carries no direction, no range and no magnitude."""
    if not affix or not affix.strip():
        return True
    return _AFFIX_REFUSE_RE.search(affix) is None


def _affix_key(*parts: str | None) -> str:
    """The affixes of one leg, normalised for comparison BETWEEN legs.

    A ladder is rungs on ONE quantity, so the inert text has to be the same
    inert text on every rung. This is not tidiness — it is the guard that keeps
    the liberal affix above from inventing a ladder out of a market that has
    none. ``2028 Electoral College margin of victory?`` is the live case: its
    ``Democratic by 211 or more`` and ``Republican by 211 or more`` legs both
    parse, point the same way, and mean OPPOSITE things, so a market holding
    only those two would otherwise read as a two-rung ladder over a quantity
    that does not exist. Comparing the labels refuses it on the labels, which is
    where the difference actually is.

    EMPTY PARTS ARE DROPPED RATHER THAN JOINED, and that is load-bearing: the
    two grammars hand this function different numbers of parts (the PRE leg has
    only a trailing affix, the POST leg a leading label AND a trailing one), so
    a positional join would key the unadorned ``Above 410M`` as ``""`` and the
    equally unadorned ``420M or above`` as ``"|"`` — the same quantity written
    two ways, refused for a difference that is an artefact of this function.
    A ladder is free to mix the two spellings and several live ones do.
    """
    return "|".join(
        cleaned for part in parts
        if (cleaned := " ".join((part or "").lower().split()))
    )


#: ``Above 410M``, ``above $68.25``, ``over 3.5%``, ``Above 600,000 bales`` —
#: the direction word LEADS and an inert unit may trail.
_CUMULATIVE_PRE_RE = re.compile(
    rf"^\s*(?P<word>{_UP_WORDS}|{_DOWN_WORDS}){_NUM}(?P<affix>{_AFFIX})\s*$", re.I)

#: ``7,175 or above``, ``$25,600 or higher``, ``3.0% or less``,
#: ``Category 3 or above``, ``26°C or below`` — the direction word TRAILS, and
#: an inert label may lead the number or a unit may trail it. This is the single
#: most common leg shape in Kalshi economics and no grammar in this module saw
#: it before CAL-P134.
_CUMULATIVE_POST_RE = re.compile(
    rf"^\s*(?P<label>{_AFFIX})\s*\$?\s*(?P<val>\d[\d,]*(?:\.\d+)?)"
    rf"\s?(?P<unit>bn|[kmbt])?\b%?(?P<affix>{_AFFIX})\s*"
    r"or\s+(?P<word>above|higher|more|greater|over|below|lower|less|under)\s*$", re.I)

#: ``20.5+ passing TDs``, ``3,299.5+ passing yards`` — a bare ``X+`` threshold
#: with a trailing inert unit (#15189). Separated from :data:`PLUS_BRACKET_RE`
#: so bare ``X+`` callers keep their contract while threshold boards carrying
#: unit suffixes sort and validate monotonically.
_CUMULATIVE_PLUS_RE = re.compile(
    rf"^\s*\$?\s*(?P<val>\d[\d,]*(?:\.\d+)?)\s?(?P<unit>bn|[kmbt])?\s*\+"
    rf"(?P<affix>{_AFFIX})\s*$",
    re.I,
)

_POST_DOWN = {"below", "lower", "less", "under"}


# --- #7650 — the DATE-shaped rung, and why it is its own grammar. -----------
#
# Everything above reads a MAGNITUDE. A date threshold is every bit as nested —
# whatever happens before Oct 1 also happens before Jan 1 — and Kalshi writes
# whole ladders that way, but ``_NUM`` cannot read one and never could:
#
#     Before Jan 1, 2027   Before Dec 1, 2026   Before Oct 1, 2026   (59693686)
#     Before April 2027    Before 2027          Before October       (109349)
#
# Every one of those returns ``None`` from :func:`parse_cumulative_leg`, so both
# markets read as ordinary non-exclusive fields and the Discover card divides
# each leg by the sum of its own nested rungs — 45.5% printed as 32.0%.
#
# THREE THINGS MAKE THIS SAFE TO ADD TO A SHARED GRAMMAR.
#
# **The word decides the sign, never the date.** ``before``/``by`` are :data:`INC`
# (a later deadline CONTAINS an earlier one, so its price can only rise);
# ``after`` is :data:`DEC`. Read off the leading word exactly as
# :func:`parse_threshold` reads it off ``above``/``below``.
#
# **A FAMILY MAY NOT MIX THE WORDS.** ``before Apr 2027`` and ``by Apr 2027`` are
# a day apart in meaning and identical in this encoding, and a set holding both
# is not a ladder anyone measured. The word is therefore folded into the leg's
# AFFIX KEY (namespaced ``date:``, which no magnitude affix can spell — the affix
# grammar admits no colon), so :func:`cumulative_outcome_ladder`'s existing
# one-affix rule refuses a mixed set for free, and refuses a set mixing date and
# magnitude legs with it. Fail-closed, the direction this module always fails.
#
# **A PARTITION STILL CANNOT SNEAK IN.** The bracketed shape a venue writes for
# disjoint date bins — ``Before Jan 2027`` / ``Jan-Mar 2027`` / ``After Mar 2027``
# — dies on the middle leg, which parses as nothing and disqualifies the whole
# market under the all-legs discriminator. A bare two-leg ``Before D`` / ``After
# D`` pair dies on ``len(directions) != 1``. Neither needs a new rule.
#
# The year fence is the fourth guard and it is doing real work: ``\d{4}`` on a
# bare number would read ``Before 5000`` — a QUANTITY leg — as the year 5000.
# Outside :data:`_PLAUSIBLE_YEARS` the leg is refused, which disqualifies its
# market and leaves it exactly where it is today.
#
# OPT-IN (``dates=False``) because this grammar is shared. Turning it on changes
# which sets :func:`cumulative_outcome_ladder` calls a ladder, and that answer is
# read by ``outcome_display``'s incoherent-rung drop, ``futures_highlights``'
# leader copy and the Discover card's divisor. Each consumer opts in once its own
# population has been measured; left off, every caller is byte-unchanged.
#
# WHO HAS OPTED IN, and who deliberately has not. The Discover path — the card's
# divisor, the incoherent-rung drop and the leader copy — passes ``dates=True``,
# on the census in ``artifacts/d352-7650/sibling-census.py`` (110 of 110
# feed cards read: 5 fields flip, 2 card numbers move, 0 bars change, 0 fields
# collapse, 0 leader captions are withheld). ``scripts/calibration_cell_exact.py``
# does NOT: it folds :func:`outcome_ladder_report` over Kalshi cells whose
# population nobody has measured for this, and it reports numbers that end up in
# certs. It keeps the narrow grammar until that cell is measured — a measurement
# instrument silently changing its own basis is the defect, not the caution.

#: A date rung has to be a plausible calendar year, not a 4-digit quantity.
_PLAUSIBLE_YEARS = range(2000, 2101)

#: The DATE ITSELF — ``September 30``, ``Dec 31, 2026``, ``2027`` — with no
#: direction word and no anchors. Named once because two grammars read it: the
#: leg that carries its own ``before/by/after`` (below) and the leg that gets
#: its direction from the market question (#7667). They must not drift apart,
#: and a shared constant is the only way to say that which a later edit cannot
#: quietly undo. ``(?P<day>\d{1,2})(?!\d)`` stops the ``20`` of ``2027`` being
#: taken as a day of the month.
_DATE_BODY = (
    r"(?:"
    r"(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
    r"(?:\s+(?P<day>\d{1,2})(?!\d))?(?:,?\s*(?P<yr>\d{4}))?"
    r"|(?P<bare>\d{4})"
    r")")

#: ``before/by/after <date>``, and nothing else on the leg. Anchored at both ends
#: for the same reason :data:`PLUS_BRACKET_RE` is: trailing prose is text this
#: grammar cannot account for, and that is exactly the text that would decide
#: whether the leg is one-sided.
_CUMULATIVE_DATE_RE = re.compile(
    rf"^\s*(?P<dword>before|by|after)\s+{_DATE_BODY}\s*\.?\s*$", re.I)

#: ``after`` is the only descending date word: a later floor contains LESS.
_DATE_DOWN = {"after"}

#: ``before D`` is the FLOOR of the period D names; ``by D`` and ``after D`` are
#: its CEILING. It matters only where the period is wider than a day — ``before
#: April 2027`` is before the 1st, ``by April 2027`` is through the 30th — and
#: because a family may not mix the words, one convention per family is enough.
_DATE_CEIL_WORDS = {"by", "after"}


def parse_cumulative_date_leg(text: str | None) -> tuple[float, str] | None:
    """A ``before/by/after <date>`` leg as ``(YYYYMMDD-sortable, direction)``.

    The value is an integer-valued float on the same scale
    :func:`parse_by_date` uses, so every grammar in this module hands the
    comparison layer one type and the sort never branches on which parser
    produced a rung. It is a SORT KEY and not a date: a month with no day is
    pinned to ``MM00`` or ``MM99`` by the word (see :data:`_DATE_CEIL_WORDS`) so
    it sits either side of every dated rung inside it, and a bare year likewise.

    Returns ``None`` — never raises — for anything else, because a leg this
    grammar cannot read must disqualify its whole market rather than be skipped.
    """
    parts = _cumulative_date_leg_parts(text)
    return None if parts is None else (parts[0], parts[1])


def _cumulative_date_leg_parts(text: str | None) -> tuple[float, str, str] | None:
    """:func:`parse_cumulative_date_leg` plus the leg's affix key.

    The affix key is the date word itself, namespaced, which is what makes the
    one-affix rule in :func:`cumulative_outcome_ladder` refuse a family that
    mixes ``before`` with ``by`` — or a date leg with a magnitude leg.
    """
    if not text:
        return None
    m = _CUMULATIVE_DATE_RE.match(text)
    if not m:
        return None
    return _date_parts_under_word(m, m.group("dword").lower(), "date")


def _date_parts_under_word(
    match: "re.Match[str]", word: str, namespace: str,
) -> tuple[float, str, str] | None:
    """A matched :data:`_DATE_BODY` read as a rung under the date word ``word``.

    Shared by the leg that carries its own ``before/by/after`` and the leg whose
    word comes from the market question (#7667), so the sort key, the year fence
    and the ceiling convention are decided in ONE place. The two callers differ
    only in where the word was found, which is exactly what ``namespace``
    records: a family may not mix the two readings, and the affix key is what
    refuses that (see :func:`cumulative_outcome_ladder`'s one-affix rule).
    """
    ceiling = word in _DATE_CEIL_WORDS
    if match.group("bare"):
        year = int(match.group("bare"))
        month_day = 1299 if ceiling else 0
    else:
        year = int(match.group("yr") or DEFAULT_YEAR)
        day = match.group("day")
        month_day = _MONTHS[match.group("mon").lower()[:3]] * 100 + (
            int(day) if day is not None else (99 if ceiling else 0))
    if year not in _PLAUSIBLE_YEARS:
        return None
    direction = DEC if word in _DATE_DOWN else INC
    return float(year * 10000 + month_day), direction, f"{namespace}:{word}"


# --- #7674 — the rung whose COMPARATOR IS IN THE QUESTION. ------------------
#
# Every grammar above reads the direction off the LEG. Polymarket's daily and
# weekly strike series do not write it there: the comparator sits in the market
# question, once, with a blank where the leg goes.
#
#     Google (GOOGL) closes above ___ on September 21?
#         $345   $350   $355   $360   $365                      (61381313)
#
# Substituting a leg into the blank gives back an ordinary ``above $345`` rung,
# so these nest exactly as hard as anything above. ``_NUM`` cannot read ``$345``
# on its own and must not: a bare magnitude carries no direction, and guessing
# one is how a bucket field becomes a fake ladder. So the card read five nested
# rungs as an independent binary set and divided its leader by their 1.939 sum —
# 0.91 printed as 0.4693, a 44.1-point split, the largest gap in the feed.
#
# THE BLANK IS THE EVIDENCE, and it is what makes this a grammar rather than a
# guess. The same weekly series ships BOTH structures with visually identical
# legs, and only the question separates them:
#
#     Will Google (GOOGL) finish week of September 21 above___?   nested
#     Apple (AAPL) closes week of Sep 21 at ___?                  exclusive
#
# A blank that no comparator immediately precedes is not read at all, so the
# ``at ___`` bucket field keeps exactly the reading it has today. Its legs are
# RANGES (``$330-$335``), which the affix rule already refuses outright — the
# two guards are independent and either one alone would hold.
#
# OPT-IN (``question=None``) for the reason the date grammar is: this widens the
# POPULATION predicate, and four reader-visible sites read it. Left unset every
# caller's answer is byte-identical, because a bare magnitude matches no grammar
# above and this branch is tried LAST.
#
# AND IT DEGRADES THE RIGHT WAY IF #3513 IS REPAIRED. That issue reports the
# blank as an INGEST defect — Polymarket's group TEMPLATE stored as the name
# while the filled per-market question sits in the same upstream payload. If the
# legs are one day filled in as ``Google closes above $345``, then
# :data:`_CUMULATIVE_PRE_RE` reads them before this branch is reached and this
# grammar silently stops matching. Additive on the way in, additive on the way
# out; neither fix is built on the other's sand.

#: A comparator IMMEDIATELY followed by the blank its leg substitutes into —
#: ``above ___``, ``above___``, ``below ___``. Immediacy is the discipline
#: :data:`THRESHOLD_RE` keeps and for the same reason: with slop allowed, a
#: direction word anywhere in a long question could claim a blank it has nothing
#: to do with ("Will the above-average rainfall continue, closing at ___?").
_QUESTION_RUNG_RE = re.compile(
    rf"(?P<word>{_UP_WORDS}|{_DOWN_WORDS})\s*_{{2,}}", re.I)


@lru_cache(maxsize=4096)
def question_ladder_direction(question: str | None) -> str | None:
    """The ladder direction a market QUESTION states, or ``None``.

    ``None`` — never a guess — for a question with no blank, for a blank that no
    comparator introduces, and for more than one direction, which is a two-sided
    or range template (``above ___ and below ___``) and not one ladder.

    The word can only ever arrive single-spaced, because the alternation it came
    from spells its multi-word branches that way, so :data:`_DOWN_ONLY_RE` is
    applied to the group exactly as the PRE grammar applies it.
    """
    if not question:
        return None
    directions = {
        INC if _DOWN_ONLY_RE.match(match.group("word")) else DEC
        for match in _QUESTION_RUNG_RE.finditer(question)
    }
    return directions.pop() if len(directions) == 1 else None


#: A leg that is ONLY a magnitude — ``$345``, ``410M``, ``26`` — carrying the
#: same inert label/affix slots the POST grammar allows and no direction of its
#: own. :func:`question_ladder_direction` supplies the direction.
_BARE_MAGNITUDE_RE = re.compile(
    rf"^\s*(?P<label>{_AFFIX})\s*{_NUM}(?P<affix>{_AFFIX})\s*$", re.I)


def _bare_magnitude_leg_parts(
    text: str, direction: str,
) -> tuple[float, str, str] | None:
    """A bare-magnitude leg, read under a direction the QUESTION supplied.

    The affix key is namespaced ``q:`` so a question-read leg can never share a
    family with a leg that carried its own comparator. Mixing the two would
    usually be one ladder written two ways, but "usually" is not a proof, and
    refusing leaves that shape exactly where it is today.
    """
    match = _BARE_MAGNITUDE_RE.match(text)
    if not match:
        return None
    if not (_affix_is_inert(match.group("label"))
            and _affix_is_inert(match.group("affix"))):
        return None
    return (
        _magnitude(match.group("val"), match.group("unit")),
        direction,
        f"q:{_affix_key(match.group('label'), match.group('affix'))}",
    )


# --- #7667 — the DEADLINE whose preposition is in the question. -------------
#
# #7674 above reads a comparator from the question and a bare MAGNITUDE from the
# leg. Polymarket's deadline series writes the same way about time: the
# preposition sits in the question, once, with a blank where the date goes.
#
#     Next Muse Spark (1.4+) released by...?
#         September 30   .45        October 31   .725          (60197960)
#
# Substituting a leg into the blank gives back an ordinary ``by October 31``
# rung, which #7650's grammar already reads. So these nest exactly as hard —
# whatever ships by Sept 30 also ships by Oct 31 — and the card divided .725 by
# the 1.175 sum of its own nested legs and printed .617, 10.8 points light.
#
# A BARE DATE IS THE AMBIGUOUS CASE, AND THE QUESTION IS WHAT RESOLVES IT. This
# is why #7650 deliberately stopped short of it. The very same legs are a
# PARTITION under a different preposition, and the venue ships both shapes with
# leg lists that are indistinguishable:
#
#     Next Muse Spark (1.4+) released by...?          nested    (60197960)
#     Will gas be below $3.75 in any state on...?     exclusive (61305564)
#
# ``on`` is not a deadline word, so the second is not read at all and keeps the
# reading — and the divisor — it has today. That control is live, and it is the
# adversarial one on purpose: its question also contains ``below``, a direction
# word, which does not bind because it introduces no blank.
#
# MEASURED, on 2026-09-21, over every open market whose name carries the blank:
# 261 use ``by``, of which 94 have date-only legs and 32 sit in the divisor's
# ``1.0 < sum <= 2.0`` band and move. The other 167 hold ``Yes``/``No`` legs
# merged in from a companion binary; an unreadable leg disqualifies its whole
# market under the all-legs rule, so they are refused and unchanged.
#
# OPT-IN, and carried by the same ``question`` argument #7674 added, because it
# is the same claim about the same sentence: the question may say WHICH WAY a
# ladder runs, never that a set of legs IS one. Every other discriminator keeps
# doing its work, and one does the deciding here — a family mixing a
# question-read date with a leg-read ``by October 31`` is refused on the affix
# key, which is namespaced ``qdate:`` for exactly that reason.

#: The blank a leg substitutes into. Polymarket writes it with dots in the date
#: templates (``by...?``) and with underscores in the strike ones (``above___``),
#: and one series writes four dots (``ChatGPT Outage by....?``, 60093934).
#: :data:`_QUESTION_RUNG_RE` above deliberately keeps its underscore-only form:
#: its population was censused for #7674 as written, and widening a grammar is
#: what earns a census, not what follows one.
_BLANK = r"(?:_{2,}|\.{2,})"

#: A deadline preposition IMMEDIATELY followed by the blank its date substitutes
#: into — ``by...?``, ``before ...``. Immediacy is the discipline
#: :data:`_QUESTION_RUNG_RE` keeps and for the same reason: with slop allowed, a
#: ``by`` anywhere in a long question could claim a blank it has nothing to do
#: with. The lookarounds are :data:`_UP_WORDS`' own, guarding the same failure —
#: the ``by`` inside "nearby", the ``after`` inside "afterwards".
_QUESTION_DATE_RE = re.compile(
    rf"(?<![a-z])(?P<dword>before|by|after)(?![a-z])\s*{_BLANK}", re.I)


@lru_cache(maxsize=4096)
def question_ladder_date_word(question: str | None) -> str | None:
    """The deadline word a market QUESTION states over a blank, or ``None``.

    ``None`` — never a guess — for a question with no blank, for a blank no
    deadline word introduces, and for more than one distinct word, which is a
    two-sided template (``after ___ and before ___``) and not one ladder.

    Also ``None`` when :func:`question_ladder_direction` reads a MAGNITUDE
    comparator out of the same sentence. A question that states both is one this
    module has no measured reading of, and the two grammars would then compete
    for the same legs — ``September 30`` parses as the magnitude 30 under a
    label, so the competition has a real winner and it is the wrong one. Refusing
    leaves such a market exactly where it is today.
    """
    if not question or question_ladder_direction(question) is not None:
        return None
    words = {
        match.group("dword").lower()
        for match in _QUESTION_DATE_RE.finditer(question)
    }
    return words.pop() if len(words) == 1 else None


#: A leg that is ONLY a date — ``September 30``, ``Dec 31, 2026``, ``2027`` —
#: carrying no preposition of its own. :func:`question_ladder_date_word`
#: supplies it. Anchored at both ends exactly as :data:`_CUMULATIVE_DATE_RE` is,
#: and over the same shared :data:`_DATE_BODY`, so a date either grammar can
#: read is read the same way by both.
_BARE_DATE_RE = re.compile(rf"^\s*{_DATE_BODY}\s*\.?\s*$", re.I)


def _bare_date_leg_parts(text: str, word: str) -> tuple[float, str, str] | None:
    """A bare-date leg, read under a deadline word the QUESTION supplied."""
    match = _BARE_DATE_RE.match(text)
    return None if match is None else _date_parts_under_word(match, word, "qdate")


def parse_cumulative_leg(
    text: str | None, *, dates: bool = False,
    question_direction: str | None = None,
    question_date_word: str | None = None,
) -> tuple[float, str] | None:
    """An outcome leg that is a cumulative threshold: ``(value, direction)``.

    Accepts the three shapes above plus the bare ``X+`` bracket the module
    already knew, so a caller has one entry point and the older grammar keeps
    its guards. Returns ``None`` for a range leg, a tail leg, a ``Yes``/``No``
    or any prose — every one of which must disqualify its market rather than be
    skipped, which is why this returns ``None`` instead of raising.

    A unit or label affix around the number is inert and is ignored (#5777); an
    affix that is NOT inert refuses the leg rather than being stripped, because
    the text this grammar cannot account for is exactly the text that decides
    whether the leg is one-sided.

    ``dates=True`` additionally reads the date rung (#7650). Off by default: the
    magnitude answer is byte-identical either way, since no date leg can match a
    magnitude pattern, but the SET-level answer a caller builds on it is not —
    see the section comment above.

    ``question_direction`` (#7674) additionally reads a BARE magnitude leg under
    a direction its market question stated. Off by default for the same reason.

    ``question_date_word`` (#7667) does the same for a BARE date leg under a
    deadline word its market question stated. Off by default, and mutually
    exclusive with ``question_direction`` at the one place both are derived —
    see :func:`question_ladder_date_word`.
    """
    parts = _cumulative_leg_parts(
        text, dates=dates, question_direction=question_direction,
        question_date_word=question_date_word)
    return None if parts is None else (parts[0], parts[1])


@lru_cache(maxsize=16384)
def _cumulative_leg_parts(
    text: str | None, *, dates: bool = False,
    question_direction: str | None = None,
    question_date_word: str | None = None,
) -> tuple[float, str, str] | None:
    """:func:`parse_cumulative_leg` plus the leg's affix key.

    Split out for :func:`cumulative_outcome_ladder`, which needs the affixes to
    compare legs to each other (see :func:`_affix_key`) and must not re-parse
    the name to get them. The public entry point keeps its two-value shape.

    The date grammar is tried LAST and only under ``dates``, so a string that
    could somehow satisfy both keeps the magnitude reading it has today. The
    question grammar (#7674) is tried after THAT, for the same reason and with
    the same consequence: a leg that carries its own comparator, or its own
    date, is never re-read under the question's.
    """
    if not text:
        return None
    m = _CUMULATIVE_PRE_RE.match(text)
    if m and _affix_is_inert(m.group("affix")):
        direction = INC if _DOWN_ONLY_RE.match(m.group("word")) else DEC
        return (_magnitude(m.group("val"), m.group("unit")), direction,
                _affix_key(m.group("affix")))
    m = _CUMULATIVE_POST_RE.match(text)
    if m and _affix_is_inert(m.group("label")) and _affix_is_inert(m.group("affix")):
        direction = INC if m.group("word").lower() in _POST_DOWN else DEC
        return (_magnitude(m.group("val"), m.group("unit")), direction,
                _affix_key(m.group("label"), m.group("affix")))
    plus = parse_plus_bracket(text)
    if plus is not None:
        _, value, direction = plus
        return value, direction, ""
    m = _CUMULATIVE_PLUS_RE.match(text)
    if m and _affix_is_inert(m.group("affix")):
        return (
            _magnitude(m.group("val"), m.group("unit")),
            DEC,
            _affix_key(m.group("affix")),
        )
    if dates:
        dated = _cumulative_date_leg_parts(text)
        if dated is not None:
            return dated
    if question_direction is not None:
        return _bare_magnitude_leg_parts(text, question_direction)
    if question_date_word is not None:
        return _bare_date_leg_parts(text, question_date_word)
    return None


@lru_cache(maxsize=8192)
def _classify_outcome_ladder_names(
    names: tuple[str | None, ...],
    dates: bool,
    question_direction: str | None,
    question_date_word: str | None,
) -> tuple[tuple[tuple[float, int], ...], str] | None:
    """Cacheable pure core of :func:`cumulative_outcome_ladder` over outcome names."""
    indexed: list[tuple[float, int]] = []
    directions = set()
    affixes: set[str] = set()
    seen: set[float] = set()
    for idx, name in enumerate(names):
        parsed = _cumulative_leg_parts(
            name,
            dates=dates,
            question_direction=question_direction,
            question_date_word=question_date_word,
        )
        if parsed is None:
            return None
        value, direction, affix = parsed
        rung = round(float(value), 6)
        if rung in seen:
            return None
        seen.add(rung)
        directions.add(direction)
        affixes.add(affix)
        indexed.append((rung, idx))
    if len(directions) != 1 or len(affixes) != 1:
        return None
    indexed.sort(key=lambda pair: pair[0])
    return tuple(indexed), directions.pop()


def cumulative_outcome_ladder(
    outcomes: Sequence[Mapping[str, object]],
    *,
    name_key: str = "name",
    dates: bool = False,
    question: str | None = None,
) -> tuple[list[tuple[float, Mapping[str, object]]], str] | None:
    """``([(value, row), ...], direction)`` when the outcome list is ONE ladder.

    The generalisation of :func:`outcome_ladder` past the bare ``X+`` leg, and
    it keeps that function's whole discriminator: at least two legs, EVERY leg a
    cumulative threshold, all legs pointing the same way, no duplicate rung
    value. Rows are returned rather than a value->price map because the truth
    law below needs ``is_winner`` and ``resolution_source`` off the same row and
    must not re-derive which leg it came from.

    A leg with no price is NOT excluded here — pricing is the caller's problem,
    and dropping it at this layer would let a ladder qualify on a subset of its
    own legs, which is how a partition silently changes population (lesson 14).

    ``dates=True`` lets the DATE rung (#7650) count as a cumulative threshold.
    Left off, this function's answer is byte-identical to its pre-#7650 one for
    every input, because the date grammar is additive and is tried last.

    ``question`` (#7674) lets a BARE magnitude leg count as a rung when the
    market question states the comparator and marks the leg's place with a
    blank. Left unset, the answer is byte-identical for the same reason.

    IT CARRIES TWO GRAMMARS AND THEY CANNOT BOTH FIRE (#7667). The same sentence
    may instead state a DEADLINE word over the blank (``released by...?``), which
    reads a BARE DATE leg. Both are the one claim — the question says which way
    the ladder runs — so both ride this argument rather than a second flag; a
    question stating a comparator AND a deadline is refused outright, at the one
    place the two are derived (:func:`question_ladder_date_word`), because the
    two grammars would otherwise compete for the same legs.

    ONE DISCRIMINATOR WEAKENS UNDER ``question`` AND THE OTHERS DO NOT. Every
    leg read this way is handed the same direction, so the "all legs point the
    same way" check below cannot fail for such a family — it is carrying no
    information there, rather than quietly passing a family it examined. What
    still has to hold is every other clause, and each is doing real work here:
    at least two legs, EVERY leg parsed (an unreadable leg still disqualifies
    the whole market), no duplicate rung value, and one affix across the family.
    The question is only allowed to say WHICH WAY a ladder runs; it is never
    allowed to say that a set of legs IS one.
    """
    if len(outcomes) < 2:
        return None
    names = tuple(
        v if isinstance((v := row.get(name_key)), str) else None
        for row in outcomes
    )
    question_direction = question_ladder_direction(question)
    question_date_word = question_ladder_date_word(question)
    classified = _classify_outcome_ladder_names(
        names, bool(dates), question_direction, question_date_word
    )
    if classified is None:
        return None
    indexed, direction = classified
    return [(rung, outcomes[idx]) for rung, idx in indexed], direction


def cumulative_ladder_is_dated(
    outcomes: Sequence[Mapping[str, object]],
    *,
    name_key: str = "name",
    question: str | None = None,
) -> bool:
    """Is this outcome list ONE cumulative ladder whose rungs are DEADLINES? (#9782)

    A date ladder is the one field where each rung carries its own deadline, so
    a market's single ``resolution_date`` can describe at most one of them — on
    Polymarket's grouped ladders it is the EARLIEST rung's, while the card leads
    with the loosest (latest) rung, which nesting makes the dearest. A magnitude
    ladder's rungs all settle on one date, so the stored date is every rung's.

    Read off the affix namespace :func:`_date_parts_under_word` stamps
    (``date:`` for a leg carrying its own word, ``qdate:`` for a bare leg read
    under the question's), never re-parsed here: the one-affix rule in
    :func:`cumulative_outcome_ladder` already guarantees a qualifying family
    carries exactly one, so this asks only which grammar it was.
    """
    if cumulative_outcome_ladder(
        outcomes, name_key=name_key, dates=True, question=question
    ) is None:
        return False
    question_direction = question_ladder_direction(question)
    question_date_word = question_ladder_date_word(question)
    for row in outcomes:
        name = row.get(name_key)
        parsed = _cumulative_leg_parts(
            name if isinstance(name, str) else None, dates=True,
            question_direction=question_direction,
            question_date_word=question_date_word)
        if parsed is None or not parsed[2].startswith(("date:", "qdate:")):
            return False
    return True


def truth_reversals(
    ordered: Sequence[tuple[float, bool]], direction: str,
) -> list[tuple[float, float]]:
    """Consecutive rungs whose GRADED RESULTS contradict containment. Evidence.

    This is the law the rest of the module does not have, and it is stronger
    than the price law in a way worth stating plainly. A price reversal has a
    defence — the book really was quoted like that, and calibration is exactly
    the business of scoring quotes that were wrong. A *truth* reversal has none.
    If the legs are cumulative thresholds over one quantity, the realized value
    V settles all of them at once::

        is_winner(above X)  ==  (V > X)

    so on a descending family the graded results, read in ascending rung order,
    can only be ``True … True False … False``. A ``False`` below a ``True`` means
    **at least one of those two labels is wrong**, and no fact about the world
    makes both correct. The curve is scoring that row against a label that
    cannot be right.

    ⚠️ THE PRICE LAW ABOVE IS LEAKAGE-FREE AND THIS ONE IS NOT. Everything
    before this section is a function of names and prices only, which is what
    lets a holdout there test stability rather than leakage. This function reads
    ``is_winner``. A rule built on it is therefore NOT in that class and must
    never be described as if it were: it is a truth-ELIGIBILITY finding of the
    same kind as the pass2_loser poison — rows removed because their ground
    truth is provably self-contradictory, not because of how they scored.
    """
    if direction not in (DEC, INC):
        raise ValueError(f"direction must be {DEC!r} or {INC!r}, got {direction!r}")
    out: list[tuple[float, float]] = []
    for (low, low_w), (high, high_w) in zip(ordered, ordered[1:]):
        broken = (not low_w and high_w) if direction == DEC else (low_w and not high_w)
        if broken:
            out.append((low, high))
    return out


def outcome_ladder_report(
    markets: Mapping[object, Sequence[Mapping[str, object]]],
    *,
    name_key: str = "name",
    price_key: str = "price",
    winner_key: str = "is_winner",
    source_key: str = "resolution_source",
    authoritative: frozenset = frozenset(
        {"api_settlement", "clean_resolution", "kalshi_api", "settlement"}),
) -> dict:
    """The OUTCOME site end to end: id partition plus the census behind it.

    ``markets`` maps market id -> its outcome rows. The market id IS the family
    here, so there is no key to collapse and none of the name site's ambiguity
    machinery applies — the only way two ladders can merge is a duplicate rung
    value, which :func:`cumulative_outcome_ladder` already refuses.

    Returns ``truth_broken`` / ``price_broken`` / ``clean`` id sets and a census
    split by resolution authority, because the split is the finding. Measured on
    ``kalshi/economics``: 0.3% of all-authoritative ladders carry a truth
    reversal against 22.2% of ladders containing a pass-2 guess — a 74x rate
    difference established by logic alone, with no model and no price.

    The three id sets are disjoint and ordered by severity: a ladder whose truth
    is broken is never also reported as merely price-broken, because the wrong
    label is the bigger claim and a caller sizing arms by addition must not
    count it twice.
    """
    truth_broken: set = set()
    price_broken: set = set()
    clean: set = set()
    census: dict[str, int] = {k: 0 for k in (
        "markets_scanned", "markets_not_a_ladder", "ladders",
        "ladders_under_two_graded_legs", "ladders_auth", "ladders_guess",
        "truth_pairs_auth", "truth_reversal_pairs_auth", "ladders_truth_broken_auth",
        "truth_pairs_guess", "truth_reversal_pairs_guess", "ladders_truth_broken_guess",
        "price_pairs", "price_reversal_pairs", "ladders_price_broken",
        "legs_truth_broken", "legs_price_broken", "legs_clean")}

    for mid, outcomes in markets.items():
        census["markets_scanned"] += 1
        read = cumulative_outcome_ladder(list(outcomes), name_key=name_key)
        if read is None:
            census["markets_not_a_ladder"] += 1
            continue
        census["ladders"] += 1
        ordered, direction = read
        graded = [(v, r) for v, r in ordered if r.get(source_key)]
        if len(graded) < 2:
            census["ladders_under_two_graded_legs"] += 1
            continue
        band = ("auth" if all(r.get(source_key) in authoritative for _, r in graded)
                else "guess")
        census[f"ladders_{band}"] += 1
        rev = truth_reversals([(v, bool(r.get(winner_key))) for v, r in graded],
                              direction)
        census[f"truth_pairs_{band}"] += len(graded) - 1
        census[f"truth_reversal_pairs_{band}"] += len(rev)
        if rev:
            census[f"ladders_truth_broken_{band}"] += 1
            census["legs_truth_broken"] += len(outcomes)
            truth_broken.add(mid)
            continue
        priced = [(v, float(r[price_key])) for v, r in ordered
                  if r.get(price_key) is not None]
        if len(priced) < 2:
            census["legs_clean"] += len(outcomes)
            clean.add(mid)
            continue
        vio = monotonicity_violations({v: p for v, p in priced}, direction)
        census["price_pairs"] += len(priced) - 1
        census["price_reversal_pairs"] += len(vio)
        if vio:
            census["ladders_price_broken"] += 1
            census["legs_price_broken"] += len(outcomes)
            price_broken.add(mid)
        else:
            census["legs_clean"] += len(outcomes)
            clean.add(mid)

    return {"truth_broken": truth_broken, "price_broken": price_broken,
            "clean": clean, "census": census}

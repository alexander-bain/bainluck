"""Entity-grounded CU comparisons for both the reader and a frozen catalog replay."""

from calendar import day_abbr, day_name, month_abbr, month_name
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from itertools import combinations, pairwise
from types import SimpleNamespace
from unicodedata import category

from app.utils.cu_frame import (
    _NUMBER,
    _normalize_window_date,
    _title_without_dates,
    normalize_comparator,
    sanitize_cu_frame,
)
from app.utils.discover_comparison_inputs import instant
from app.utils.discover_entity_art import ambiguous_art_keys, resolve_entity_art
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY
from app.utils.futures_liveness import (
    BOOK_REFUSED_KEY,
    ENTITY_LINKS_METADATA_KEY,
    MARKET_SHAPE_METADATA_KEY,
    VENUE_SETTLED_KEY,
    leg_is_graded,
    market_reads_settled,
    served_market_status,
)
from app.utils.futures_unsupported_price import market_is_proved_exclusive_field

MAX_AGE = timedelta(hours=12)
# Minimum precision of a canonical ISO window for one period. Keep the
# full grounded date in the key even when a coarser one would suffice.
# A date cannot distinguish times within a day, or define both ends of
# a multi-year or unbounded span. Those need richer structured slots.
_MIN_WINDOW_LENGTH = {"annual": 4, "quarterly": 7, "monthly": 7, "weekly": 10, "daily": 10}
_SIGNS = {"gt": ">", "gte": "≥", "lt": "<", "lte": "≤", "eq": "="}
_SCALES = {"k": 3, "m": 6, "b": 9, "t": 12}
_SUBJECTS = {
    "team": "Team",
    "person": "Person",
    "organisation": "Organization",
    "place": "Place",
    "creative_work": "Title",
    "competition": "Competition",
    "event_concept": "Event",
}


#: A contender can be withheld alone, and the rest of its group staged for review, only
#: for one of these (#16673). Each is a fault of that contender's own quotes or title
#: and says nothing about its siblings: a quote older than ``MAX_AGE``, a probability or
#: quote that is missing, or a title without the linked subject's exact canonical name
#: where its siblings print theirs. No check is changed: the contender still fails it
#: and is never shown. Every other refusal still stops the whole group.
_STALE, _UNPRICED, _INEXACT = "stale_quote", "missing_probability", "inexact_name"
_WITHHELD_ALONE = {"quote_age": _STALE, "missing_quote": _UNPRICED}
#: The one reason a card gives for a contender with several, in this order.
_REASONS = (_STALE, _UNPRICED, _INEXACT)
_QUOTES = ("current_yes_bid", "current_probability", "current_yes_ask")
#: The quotes of a claim's Yes and No sides that a venue's book makes add up, as
#: ``_claim_leg`` reads them. A test holds the two together.
_PAIRED = {
    "polymarket": (
        ("current_probability", "current_probability"),
        ("current_yes_bid", "current_yes_ask"),
        ("current_yes_ask", "current_yes_bid"),
    ),
    "kalshi": (
        ("current_yes_bid", "current_yes_bid"),
        ("current_yes_ask", "current_yes_ask"),
    ),
}


@dataclass
class Replay:
    cards: list = field(default_factory=list)
    market_rejections: Counter = field(default_factory=Counter)
    group_rejections: Counter = field(default_factory=Counter)
    candidates: int = 0
    artwork: Counter = field(default_factory=Counter)
    displayed: Counter = field(default_factory=Counter)
    #: Review candidates only (``stage_partial``). Never a reader's card: no caller
    #: that serves readers asks for them, and ``cards`` is built without them.
    staged: list = field(default_factory=list)
    #: Why a refused group could not be staged either, one reason per group.
    staged_rejections: Counter = field(default_factory=Counter)


class Rejected(ValueError):
    """One primary reason per rejected input or candidate group."""


def _require(ok, reason):
    if not ok:
        raise Rejected(reason)


def _id(x):
    return type(x) is int and x > 0


def _text(x):
    return isinstance(x, str) and x and x == x.strip()


def _number(value):
    _require(type(value) in (int, float, Decimal), "missing_quote")
    point = Decimal(str(value))
    _require(point.is_finite(), "bad_quote")
    return point


def _book(m, now, *, any_age=False):
    """When this market stops being showable. Refuses it by raising.

    ``any_age`` sets aside only the age of its quotes, for ``_leg_faults`` to ask what
    else is wrong with a leg already known to be stale.
    """
    meta = m["market_metadata"]
    _require(
        m.get("status") == "open"
        and m.get("event_id") is None
        and m.get("settled_at") is None
        and not m.get("resolved")
        and meta.get(BOOK_REFUSED_KEY) is None
        and meta.get(VENUE_SETTLED_KEY) is None,
        "not_live",
    )
    legs = m.get("outcomes")
    _require(
        isinstance(legs, (list, tuple)) and legs and all(isinstance(o, dict) for o in legs),
        "missing_legs",
    )
    record = SimpleNamespace(
        status=m["status"],
        market_metadata=meta,
        mutually_exclusive=m.get("mutually_exclusive"),
        outcomes=[
            SimpleNamespace(
                is_winner=o.get("is_winner"), resolution_source=o.get("resolution_source")
            )
            for o in legs
        ],
    )
    _require(
        served_market_status(record) == "open" and not market_reads_settled(record, now=now),
        "settled",
    )
    deadlines = [instant(m.get("resolution_date"))]
    if m.get("expiration_time") is not None:
        deadlines.append(instant(m["expiration_time"]))
    _require(all(t and t > now for t in deadlines), "closed")
    seen = set()
    bid_total = ask_total = Decimal(0)
    for o in legs:
        _require(
            _id(o.get("id"))
            and _id(o.get("market_id"))
            and o["market_id"] == m["id"]
            and _text(o.get("external_id"))
            and o["external_id"] not in seen,
            "wrong_outcome",
        )
        seen.add(o["external_id"])
        _require(
            not leg_is_graded(o.get("is_winner"), o.get("resolution_source"))
            and o.get("resolution_source") is None
            and o.get("status", "open") == "open",
            "settled",
        )
        stamp = instant(o.get("last_updated"))
        in_date = stamp and now - MAX_AGE < stamp <= now
        _require(in_date or any_age, "quote_age")
        if in_date:
            deadlines.append(stamp + MAX_AGE)
        bid, p, ask = (
            _number(o.get(k)) for k in ("current_yes_bid", "current_probability", "current_yes_ask")
        )
        _require(0 < bid <= p <= ask < 1, "bad_book")
        _require(ask - bid <= Decimal("0.10"), "wide_spread")
        bid_total += bid
        ask_total += ask
    # Only a proved, exhaustive single-winner field must admit a total of one.
    # Count the whole book, including options beyond the six displayed rows.
    shape = meta.get(MARKET_SHAPE_METADATA_KEY)
    if m.get("market_type") == "field" and isinstance(shape, dict):
        relation = shape.get("outcome_relation")
        _require(relation is None or isinstance(relation, str), "invalid_shape")
        if market_is_proved_exclusive_field(m["market_type"], meta):
            count = shape.get("outcome_count")
            _require(count is None or str(count) == str(len(legs)), "incomplete_field")
            _require(bid_total <= 1 <= ask_total, "impossible_field")
    return min(deadlines)


def _level(frame):
    value = frame["value"]
    if value is None:
        return None
    token = value.lower().replace(",", "").replace("−", "-")
    exponent = _SCALES.get(token[-1], 0)
    _require(len(token) <= 24, "unsafe_value")
    return Decimal(token[:-1] if exponent else token).scaleb(exponent)


def _unit(frame):
    unit = frame["unit"]
    if unit is None:
        return ""
    # Case is significant for physical units. Never assume a currency from a magnitude.
    return {"$": "USD", "US$": "USD", "percent": "%"}.get(unit, unit)


def _ids(payload, slot):
    ids = payload.get(slot)
    _require(
        isinstance(ids, list) and all(_id(x) for x in ids) and len(set(ids)) == len(ids),
        "invalid_links",
    )
    return ids


def _printed_window_matches(window, title):
    """Recheck the stored ISO date against actual literals, including unpadded days."""
    if not isinstance(window, str) or len(window) not in (7, 10) or not window[:4].isdigit():
        return False
    # The writer accepts up to 40 characters, with the year first or last.
    # Only the writer decides which spellings are dates. Require its exact
    # normalized output, including day/month precision, for the same title.
    year = window[:4]
    start = title.find(year)
    while start != -1:
        end = start + len(year)
        for i in range(start - 1, max(-1, end - 41), -1):
            if title[i].isalnum() and (not i or not title[i - 1].isalnum()):
                if _normalize_window_date(title[i:end], title) == window:
                    return True
        if title[end : end + 1] == "-":
            for stop in range(start + 6, min(len(title), start + 10) + 1):
                if _normalize_window_date(title[start:stop], title) == window:
                    return True
        start = title.find(year, end)
    return False


# Calendar evidence can only veto a bare year. It never supplies a new
# window, and the number of days, weeks, months, etc. need not be numeric.
_CALENDAR_PARTS = {
    name.upper()
    for names in (month_name, month_abbr, day_name, day_abbr)
    for name in names
    if name
} | set(
    "SEPT HOUR HOURS HOURLY DAY DAYS DAILY WEEK WEEKS WEEKLY WEEKEND WEEKENDS "
    "FORTNIGHT FORTNIGHTS MONTH MONTHS MONTHLY QUARTER QUARTERS QUARTERLY "
    "HALF HALVES SEMESTER SEMESTERS SPRING SUMMER FALL AUTUMN WINTER".split()
)


def _partial_window(title):
    """Inspect the whole claim outside its exact linked subject."""
    tokens = "".join(c if c.isalnum() else " " for c in title).upper().split()
    if _CALENDAR_PARTS.intersection(tokens):
        return True
    codes = {"Q1", "Q2", "Q3", "Q4", "H1", "H2"}
    tokens += [a + b for a, b in pairwise(tokens) if len(a) == len(b) == 1]
    return any(t in codes or t[::-1] in codes for t in tokens)


def _starts_with_quantity(text, frame):
    """Only the validated number with its own unit can explain a numeric suffix."""
    number = _NUMBER.match(text)
    value, unit = frame["value"], frame["unit"]
    if not number or not value or not unit:
        return False
    if number.group().replace(",", "") != value.replace(",", ""):
        return False
    tail = text[number.end() :].lstrip().casefold()
    unit = unit.casefold()
    # The words between number and unit must agree with the stored direction.
    # Let CU decide which comparator spellings are equivalent.
    for i in range(len(tail)):
        if not tail.startswith(unit, i):
            continue
        end = i + len(unit)
        if tail[end : end + 1].isalnum() or tail[end : end + 1] == "_":
            continue
        if not i:
            return True
        if tail[:i].strip() == "+":
            return frame["comparator"] == "gte"
        if tail[i - 1].isspace():
            comparison = normalize_comparator(tail[:i])
            return comparison is not None and comparison == frame["comparator"]
    return False


def _period_text(title, subjects, entities):
    if len(subjects) != 1:
        return title
    # Ambiguous names must still reach the group identity check. Dropping
    # just that subject here could leave a misleading partial ladder.
    try:
        before, after = _without_subject(title, entities[subjects[0]]["canonical_name"])
    except Rejected:
        return title
    return title if after is None else before + " " + after


def _standalone_year(title, frame):
    """A year-only key must describe the entire printed period."""
    year = frame["window_date"]
    left, found, right = title.partition(year)
    # Removing just the proposed year must remove the same date as CU.
    if not found or _title_without_dates(title) != left + " " + right:
        return False
    if _partial_window(title):
        return False
    # The nearest number on either side may be a second year, even
    # across intervening words. Only the saved threshold can explain it.
    # A quote marks an abbreviated year even if its digits match the value.
    short = []
    for after_year, side in ((False, left), (True, right)):
        numbers = list(_NUMBER.finditer(side))
        for number in numbers:
            digits = number.group().lstrip("+-−")
            if len(digits) != 2 or not digits.isdecimal():
                continue
            if side[: number.start()].rstrip().endswith(("'", "’", "‘", "ʼ")):
                return False
            # Earlier numbers can belong to other qualifiers, e.g. a division.
            if after_year or number is numbers[-1]:
                short.append(number.group())
    if short and short != [frame["value"]]:
        return False
    # A dash can introduce either a second year (2032–’33) or the actual
    # threshold (2032 — 15+ points). Never infer a quantity from the digits.
    for after_year, side in ((False, left[::-1]), (True, right)):
        side = side.lstrip()
        if not side or (category(side[0]) != "Pd" and side[0] not in "−/⁄"):
            continue
        rest = side[1:].lstrip()
        if after_year and _starts_with_quantity(rest, frame):
            continue
        if rest.lstrip("'’‘ʼ").lstrip()[:1].isdigit():
            return False
    return True


def _validated_frame(raw, title):
    drops = {}
    frame, _ = sanitize_cu_frame(raw, title=title, slot_drops=drops)
    _require(frame is not None, "invalid_frame")
    window = raw.get("window_date")
    if "window_date" in drops and _printed_window_matches(window, title):
        drops.pop("window_date")
        frame["window_date"] = window
    _require(frame["window_date"] and not frame["window_date"].startswith("--"), "missing_window")
    _require(frame["horizon_kind"], "missing_horizon")
    _require(not drops, "invalid_slots")
    minimum = _MIN_WINDOW_LENGTH.get(frame["horizon_kind"])
    _require(minimum and len(frame["window_date"]) >= minimum, "ambiguous_window")
    return frame


def _bind(m, entities):
    meta = m.get("market_metadata")
    _require(isinstance(meta, dict), "no_profile")
    profile = meta.get(DISCOVER_LLM_METADATA_KEY, meta.get("cu_profile"))
    _require(isinstance(profile, dict) and profile.get("schema_version") == 2, "no_profile")
    raw = profile.get("frame")
    _require(isinstance(raw, dict) and not profile.get("frame_drop_reason"), "no_frame")
    links = meta.get(ENTITY_LINKS_METADATA_KEY)
    _require(isinstance(links, dict) and _text(links.get("batch")), "no_links")
    title, options = _ids(links, "title"), _ids(links, "options")
    _require(
        _text(m.get("name"))
        and _text(m.get("external_id"))
        and _text(m.get("category"))
        and m.get("source") in ("kalshi", "polymarket"),
        "bad_market",
    )
    frame = _validated_frame(raw, m["name"])
    window = frame["window_date"]
    _require(
        not profile.get("frame_slot_drops") and profile.get("junk_flags") in (None, [], ["ladder"]),
        "invalid_slots",
    )
    multi = m.get("market_type") == "field"
    if multi:
        _require(_text(m.get("group_id")) and len(options) >= 3, "missing_field_links")
        subjects = options
    else:
        _require(
            m.get("market_type") in ("claim", "container_member")
            and len(title) == 1
            and not options,
            "ambiguous_subject",
        )
        primary = profile.get("subject_entity_id")
        _require(primary is None or (_id(primary) and primary == title[0]), "subject_conflict")
        subjects = title
    for eid in subjects:
        e = entities.get(eid)
        _require(
            isinstance(e, dict)
            and _id(e.get("id"))
            and e["id"] == eid
            and _text(e.get("kind"))
            and _text(e.get("canonical_name"))
            and e.get("kind") in _SUBJECTS
            and isinstance(e.get("sport_key") or "", str),
            "unknown_entity",
        )
    kinds = {(entities[i]["kind"], entities[i].get("sport_key") or "") for i in subjects}
    _require(len(kinds) == 1, "mixed_entities")
    kind, sport = kinds.pop()
    if len(window) == 4:
        claim = _period_text(m["name"], subjects, entities)
        _require(_standalone_year(claim, frame), "ambiguous_window")
    cmp = frame["comparator"]
    measure = frame["measure"]
    level = _level(frame)
    unit = _unit(frame)
    podium = multi and measure == "ranking" and cmp == "eq"
    if podium:
        _require(m.get("mutually_exclusive") is True and level in (1, 2, 3), "bad_rank")
    elif level is not None:
        _require(cmp in ("gt", "gte", "lt", "lte") and unit, "bad_threshold")
    else:
        _require(multi and cmp is None, "missing_value")
    if not multi and profile.get("subject_resolved") is True and primary is None:
        ref = profile.get("subject_ref")
        _require(_text(ref) and ref == entities[title[0]].get("external_ref"), "subject_conflict")
    if not multi and kind in ("competition", "event_concept"):
        # A league mentioned as context is not evidence for an unlinked player.
        _require(
            primary == title[0] or profile.get("subject_resolved") is True, "ambiguous_subject"
        )
    key = (
        m["source"],
        m["category"],
        kind,
        sport,
        measure,
        unit,
        cmp or "",
        frame["horizon_kind"],
        window,
        m["group_id"] if multi else "",
        links["batch"],
    )
    return key, level, subjects


def _claim_leg(m, entity):
    legs = m["outcomes"]
    if len(legs) == 1 and m["market_type"] == "claim":
        # A title link alone cannot turn another subject's outcome into a Yes.
        name = legs[0].get("name")
        _require(
            _text(name)
            and name.casefold() != "no"
            and name in ("Yes", entity["canonical_name"]),
            "ambiguous_leg",
        )
        return legs[0]
    _require(
        len(legs) == 2
        and all(_text(o.get("name")) for o in legs)
        and {o["name"] for o in legs} == {"Yes", "No"},
        "ambiguous_leg",
    )
    yes, no = legs
    if yes["name"] == "No":
        yes, no = no, yes
    # Float transport noise only, below one stored probability or quote increment.
    epsilon = Decimal("1e-9")
    # The Polymarket writer records the same book from opposite sides.
    # Check the stored values. Never derive a missing price from the other leg.
    if m["source"] == "polymarket":
        for a, b in (
            ("current_probability", "current_probability"),
            ("current_yes_bid", "current_yes_ask"),
            ("current_yes_ask", "current_yes_bid"),
        ):
            _require(
                abs(_number(yes[a]) + _number(no[b]) - 1) <= epsilon,
                "inconsistent_pair",
            )
    else:
        bid = _number(yes["current_yes_bid"]) + _number(no["current_yes_bid"])
        ask = _number(yes["current_yes_ask"]) + _number(no["current_yes_ask"])
        _require(bid <= 1 + epsilon and ask >= 1 - epsilon, "inconsistent_pair")
    return yes


def _align(m, subjects, entities):
    legs = m["outcomes"]
    if len(subjects) == 1:
        entity = entities[subjects[0]]
        for o in legs:
            if o.get("team_id") is not None:
                _require(
                    entity["kind"] == "team"
                    and _id(o["team_id"])
                    and entity.get("source_team_id") == o["team_id"],
                    "option_team",
                )
        return {subjects[0]: _claim_leg(m, entity)}
    # cu_entity_links.options is a sorted SET, never an outcome-position array.
    _require(len(legs) == len(subjects), "incomplete_field")
    names = {entities[i]["canonical_name"]: i for i in subjects}
    _require(len(names) == len(subjects), "ambiguous_name")
    bound = {}
    for o in legs:
        _require(_text(o.get("name")), "option_identity")
        eid = names.get(o["name"])
        _require(eid and eid not in bound, "option_identity")
        if o.get("team_id") is not None:
            _require(
                entities[eid]["kind"] == "team"
                and _id(o["team_id"])
                and entities[eid].get("source_team_id") == o["team_id"],
                "option_team",
            )
        bound[eid] = o
    return bound


def _check_curve(points, cmp):
    for left, right in pairwise(points):
        if cmp in ("lt", "lte"):
            left, right = right, left
        _require(
            all(
                left[k] > right[k]
                for k in ("current_probability", "current_yes_bid", "current_yes_ask")
            ),
            "non_monotone",
        )


def _column(level, cmp, unit):
    if level is None:
        return "Chance"
    if cmp == "eq":
        return f"#{int(level)}"
    value = format(level, "f")
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    suffix = "%" if unit == "%" else " " + unit
    return _SIGNS[cmp] + " " + value + suffix


# Only ordinary question wording and whole-year terms can disappear behind
# a year-only heading. Unknown qualifiers need more than a bare year.
_ANNUAL_WORDS = frozenset(
    "a the in for of over during throughout across all full whole entire calendar "
    "annual year total end by will would have get make record reach earn score "
    "hit finish with accumulate post tally".split()
)


def _words(text):
    return "".join(c if c.isalnum() else " " for c in text.casefold()).split()


def _annual_label(claim, level, measure, unit, cmp, year):
    """Account for the entire claim before shortening it to a measure and year."""
    # A compact label like 'Home wins 10 2032' has no sentence to interpret.
    # Preserve its complete label, including any scope, across every rung.
    parts = claim.rsplit(None, 2)
    if len(parts) == 3 and parts[2] == year and _NUMBER.fullmatch(parts[1]):
        label = parts[0].strip()
        if _level({"value": parts[1]}) == level and _words(label)[-1:] == [unit.casefold()]:
            if _words(label) != _words(measure):
                _require(len(label) <= 60, "ambiguous_window")
                return label
            return None

    # A trailing attribution belongs to the displayed statistic. Retain
    # the literal phrase and still validate everything before it.
    label = None
    tokens = claim.rstrip(" ?").split()
    for i, token in enumerate(tokens[1:-1], 1):
        if token.casefold() == "by" and tokens[i - 1].casefold() == unit.casefold():
            if year in tokens[:i] and unit == measure and all(t.isalpha() for t in tokens[i + 1 :]):
                label = " ".join(tokens[i - 1 :]).capitalize()
                _require(len(label) <= 60, "ambiguous_window")
                claim = " ".join(tokens[:i])
                break

    # Mask only a quantity validated by CU. No event names or lists of
    # sports phases are needed, even when the qualifier precedes the year.
    def mask(match):
        token = match.group()
        return " " if _level({"value": token}) == level else token

    words = _words(_NUMBER.sub(mask, claim.replace(year, " ")))
    allowed = _ANNUAL_WORDS.union(_words(measure), _words(unit))
    i = 0
    while i < len(words):
        for length in range(min(3, len(words) - i), 0, -1):
            if normalize_comparator(" ".join(words[i : i + length])) == cmp:
                i += length
                break
        else:
            _require(words[i] in allowed, "ambiguous_window")
            i += 1
    return label


def _check_podium(entries, levels, matrix):
    _require(levels in ([1, 2], [1, 2, 3]), "incomplete_podium")
    required = []
    for market, level, _ in entries:
        if market_is_proved_exclusive_field(market["market_type"], market["market_metadata"]):
            # A proved complete field cannot share its rank with more contenders.
            _require(len(market["outcomes"]) == len(matrix), "incomplete_podium")
            required.append(level)

    # Reserve every bid first. Each contender can finish in only one slot.
    bids = Counter()
    remaining = []
    for points in matrix.values():
        room = Decimal(1)
        widths = {}
        for rank, (_, leg) in points.items():
            bid = _number(leg["current_yes_bid"])
            bids[rank] += bid
            room -= bid
            widths[rank] = _number(leg["current_yes_ask"]) - bid
        _require(room >= 0, "impossible_podium")
        remaining.append((room, widths))
    _require(max(bids.values()) <= 1, "impossible_podium")

    # Only proved exhaustive ranks must fill 100%. Check every subset (at
    # most seven). Its columns share each contender's remaining room, even
    # when each column on its own could cover the shortfall with its asks.
    for size in range(1, len(required) + 1):
        for ranks in combinations(required, size):
            need = size - sum(bids[r] for r in ranks)
            available = sum(min(room, sum(w[r] for r in ranks)) for room, w in remaining)
            _require(available >= need, "impossible_podium")


def _table(key, entries, entities, now, duplicate_legs):
    source, _, kind, _, measure, unit, cmp, horizon, window, group, _ = key
    podium = cmp == "eq"
    matrix = defaultdict(dict)
    deadlines = []
    stamps = []
    labels = set()
    for market, level, subjects in entries:
        if len(window) == 4 and cmp:
            claim = _period_text(market["name"], subjects, entities)
            labels.add(_annual_label(claim, level, measure, unit, cmp, window))
            _require(len(labels) == 1, "ambiguous_window")
        deadlines.append(_book(market, now))
        for o in market["outcomes"]:
            _require(o["id"] not in duplicate_legs, "duplicate_leg")
            stamps.append(instant(o["last_updated"]))
        for eid, leg in _align(market, subjects, entities).items():
            _require(level not in matrix[eid], "duplicate_rung")
            matrix[eid][level] = (str(market["id"]), leg)
    _require(len(matrix) >= 3, "too_few_entities")
    _require(len({entities[i]["canonical_name"] for i in matrix}) == len(matrix), "ambiguous_name")
    levels = set().union(*(set(points) for points in matrix.values()))
    _require(all(set(points) == levels for points in matrix.values()), "missing_rung")
    _require(None not in levels or len(levels) == 1, "mixed_levels")
    levels = sorted(levels)
    if podium:
        _check_podium(entries, levels, matrix)
    elif cmp:
        for points in matrix.values():
            _check_curve([points[x][1] for x in levels], cmp)
    # Validate the entire curve first. Show only actual rungs, never estimates.
    if len(levels) > 3:
        levels = [levels[0], levels[len(levels) // 2], levels[-1]]
    rows = []
    for eid, points in matrix.items():
        cells = [points[x] for x in levels]
        rows.append(
            dict(
                name=entities[eid]["canonical_name"],
                entity_id=eid,
                cell_markets=[mid for mid, _ in cells],
                outcome_ids=[str(o["id"]) for _, o in cells],
                probabilities=[float(o["current_probability"]) for _, o in cells],
            )
        )
    rows.sort(key=lambda r: (-r["probabilities"][0], r["entity_id"]))
    highs = [max(r["probabilities"][j] for r in rows) for j in range(len(levels))]
    # The existing table has space for six. A hidden leader must leave
    # its column neutral even when a visible probability rounds to a tie.
    rows = rows[:6]
    highs = [
        high if any(r["probabilities"][j] == high for r in rows) else None
        for j, high in enumerate(highs)
    ]
    mode = "podium" if podium else "field" if group else "threshold"
    title = measure.replace("price", "value").replace("_", " ").capitalize()
    if group and not cmp:
        title = entries[0][0]["name"]
    else:
        if labels:
            title = labels.pop() or title
        title = f"{title} · {window}"
    return dict(
        kind="milestones",
        cu=mode,
        source=source,
        subject=_SUBJECTS[kind],
        title=title,
        section={"field": "Field", "podium": "Podium", "threshold": "Thresholds"}[mode],
        columns=[_column(x, cmp, unit) for x in levels],
        by_subject=True,
        field_highs=highs,
        market_ids=sorted({mid for r in rows for mid in r["cell_markets"]}, key=int),
        rows=rows,
        oldest_quote=min(stamps).isoformat(),
        expires_at=min(deadlines).isoformat(),
    )


def _rung_signatures(m, level=None):
    """Negative evidence only. Never extract an entity or a new rung from a title."""
    name = m.get("name")
    if not _text(name) or not _text(m.get("source")):
        return
    # Keep the exact subject, statistic and period. On a bound contract only
    # mask the CU-validated quantity. A rejected contract may have no frame.
    undated = _title_without_dates(name) if level is not None else None
    for match in _NUMBER.finditer(name):
        left, right = name[: match.start()], name[match.end() :]
        if level is not None:
            token = match.group()
            if len(token) > 24 or _level({"value": token}) != level:
                continue
            # A day or year can equal the threshold. The literal must survive
            # CU date removal at this position, not just somewhere in the title.
            if _title_without_dates(left) + token + _title_without_dates(right) != undated:
                continue
        yield m["source"], left, right


def _without_subject(text, name):
    before, found, after = text.partition(name)
    if not found:
        # Missing subject text must differ from a name at the end (empty suffix).
        return text, None
    _require(
        not before[-1:].isalnum() and not after[:1].isalnum() and name not in after,
        "ambiguous_subject",
    )
    return before, after


def _claim_signatures(entries, entities):
    """Only the quantity position shared by all claims can identify missing siblings."""
    # People can lack a sport on the registry. Preserve market-level context.
    sport = entries[0][0].get("llm_sport_category")
    common = None
    signatures = defaultdict(set)
    for m, level, (eid,) in entries:
        _require(m.get("llm_sport_category") == sport, "mixed_sports")
        # Only an exact, already linked subject and the validated number may
        # vary. Keep qualifiers such as the particular statistic verbatim.
        name = entities[eid]["canonical_name"]
        shapes = set()
        for source, left, right in _rung_signatures(m, level):
            if name in m["name"] and name not in left and name not in right:
                continue
            shape = (_without_subject(left, name), _without_subject(right, name))
            shapes.add(shape)
            signatures[shape].add(((source, left, right), eid))
        common = shapes if common is None else common & shapes
        _require(common, "mixed_wording")
    _require(len(common) == 1, "ambiguous_rung")
    return signatures[common.pop()]


def _count_counterpart(signature, measure, unit):
    """Look for a split count only to veto a table, never to supply a cell."""
    # Only the exact CU count noun next to the quantity can lose a trailing
    # s. Do not stem names, time periods, arbitrary units or other words.
    if not measure.isalpha() or not measure.endswith("s") or unit not in (measure, measure[:-1]):
        return None
    source, left, right = signature
    gap = "+ " if right.startswith("+ ") else " "
    label = gap + unit
    if not right.startswith(label):
        return None
    tail = right[len(label) :]
    if tail and (tail[0].isalnum() or tail[0] == "_"):
        return None
    alternate = measure[:-1] if unit == measure else measure
    return source, left, gap + alternate + tail


def _group_vetoes(groups, rejected, entities):
    """An unbound sibling cannot be made safe by omitting it before _book."""
    fields = defaultdict(set)
    curves = defaultdict(set)
    singles = defaultdict(set)
    blocked = {}
    # A changed link batch or classifier slot can split a curve into
    # individually plausible tables before any quote gets checked. Never
    # join across keys or let one partition hide a bad sibling in another.
    owners = {}

    def register(scope, key):
        previous = owners.setdefault(scope, key)
        if previous != key:
            blocked[previous] = blocked[key] = "split_curve"

    for key, entries in groups.items():
        first = entries[0][0]
        _, _, _, _, measure, unit, _, horizon, window, *_ = key
        if first["market_type"] == "field":
            fields[first["source"], first["group_id"]].add(key)
            # A rank can lose its level and bind as a plain field.
            register((first["source"], first["group_id"], measure, horizon, window), key)
            continue
        try:
            signatures = _claim_signatures(entries, entities)
        except Rejected as exc:
            blocked[key] = str(exc)
            # Keep exact sibling evidence even if the group failed wording or
            # sport checks. Apply the same singular/count veto below.
            signatures = {
                (signature, eid)
                for market, level, (eid,) in entries
                for signature in _rung_signatures(market, level)
            }
        for signature, eid in signatures:
            # An exact printed claim and the same linked ID are both
            # needed. Namesakes and separate dates stay independent.
            register((signature, eid), key)
            curves[signature].add(key)
            if other := _count_counterpart(signature, measure, unit):
                if unit == measure:
                    source, left, right = other
                    singles[source, left + "1" + right].add((key, eid))
                else:
                    curves[other].add(key)
    # A linked singular may have bound under a separate unit. Neither
    # partial group may bypass validation of the other group's book.
    if singles:
        for key, entries in groups.items():
            if entries[0][0]["market_type"] == "field":
                continue
            for m, level, (eid,) in entries:
                if level == 1:
                    # Identical wording can refer to different linked subjects.
                    for other, subject in singles.get((m["source"], m["name"]), ()):
                        if eid == subject:
                            blocked[key] = blocked[other] = "split_unit"
    for m in rejected:
        if m.get("status") != "open" or m.get("event_id") is not None:
            continue
        if _text(m.get("source")) and _text(m.get("group_id")):
            for key in fields.get((m["source"], m["group_id"]), ()):
                blocked[key] = "unbound_sibling"
        if singles and _text(m.get("source")) and _text(m.get("name")):
            for key, _ in singles.get((m["source"], m["name"]), ()):
                blocked[key] = "unbound_sibling"
        if curves:
            for signature in _rung_signatures(m):
                for key in curves.get(signature, ()):
                    blocked[key] = "unbound_sibling"
    return blocked


def _sent(value):
    """Whether the venue sent this quote at all, by the book's own test."""
    try:
        _number(value)
    except Rejected as exc:
        return str(exc) != "missing_quote"
    return True


def _as_if_priced(leg):
    """The leg with each quote the venue did not send given its nearest sent neighbour.

    Only to ask the book what else it refuses. Never shown. A valid book has
    bid <= probability <= ask, so a filled value adds no comparison a valid book could
    fail: the ones that can fail are between quotes the venue sent. None when it sent
    no quote at all, and there is nothing to compare.
    """
    bid, p, ask = (leg.get(k) if _sent(leg.get(k)) else None for k in _QUOTES)
    if p is None:
        p = bid if bid is not None else ask
    if p is None:
        return None
    filled = (p if bid is None else bid, p, p if ask is None else ask)
    return {**leg, **dict(zip(_QUOTES, filled, strict=True))}


def _leg_faults(market, leg, now):
    """The faults one leg has alone. Anything else the book refuses is raised.

    A fault of its own excuses a leg from that one check and from no other. So each
    time the book stops on one, the leg is put to it again with that fault set aside:
    a stale quote whatever its age, an unsent one as ``_as_if_priced``. A wide
    or crossed book behind a stale stamp or a missing probability still refuses the
    group.
    """
    found, probe = set(), leg
    while probe is not None:
        try:
            _book({**market, "outcomes": [probe]}, now, any_age=_STALE in found)
            break
        except Rejected as exc:
            reason = _WITHHELD_ALONE.get(str(exc))
            if reason is None or reason in found:
                raise
            found.add(reason)
            if reason == _UNPRICED:
                probe = _as_if_priced(probe)
    return found


def _own_faults(market, now):
    """The legs of one market that cannot be shown, each with its reasons. Empty when
    the book passes.

    ``_book`` decides, and it stops at the first leg it refuses. So when it stops for a
    fault a leg has alone, every leg is put to it again by itself (``_leg_faults``): a
    leg after the stale one may be crossed, settled or too wide, and that refuses the
    whole group whatever order the legs and markets came in.
    """
    try:
        _book(market, now)
        return {}
    except Rejected as exc:
        if str(exc) not in _WITHHELD_ALONE:
            raise
    legs = market["outcomes"]
    # The book stopped before it had compared every leg's identity with the others.
    ids = [o.get("external_id") for o in legs]
    _require(len(set(ids)) == len(ids), "wrong_outcome")
    return {leg["id"]: found for leg in legs if (found := _leg_faults(market, leg, now))}


def _pair_as_far_as_sent(market):
    """A two-sided claim with each unsent quote given the value its partner implies.

    Only to ask ``_claim_leg`` whether the two sides agree. Never shown. A filled
    quote makes its own comparison hold exactly, so the pair can fail only on two
    quotes the venue did send. The market itself when both sides sent everything.
    """
    legs = market["outcomes"]
    if len(legs) != 2:
        return market
    # Which side is Yes does not matter here: each venue's pairing is its own mirror.
    yes, no = (dict(o) for o in legs)
    for a, b in _PAIRED[market["source"]]:
        if _sent(yes.get(a)) and _sent(no.get(b)):
            continue
        if _sent(yes.get(a)):
            no[b] = 1 - _number(yes[a])
        elif _sent(no.get(b)):
            yes[a] = 1 - _number(no[b])
        else:
            yes[a] = no[b] = Decimal("0.5")
    sides = {yes["id"]: yes, no["id"]: no}
    return {**market, "outcomes": [sides[o["id"]] for o in legs]}


def _first_reason(reasons):
    """One reason per contender, the same whatever order its faults were met in."""
    return next((reason for reason in _REASONS if reason in reasons), None)


def _as_sent_by_every_contender(key, entries, rungs):
    """What the whole group must answer before anyone is left out of it.

    ``rungs``: each contender's ``(level, market, leg the table would print)``, every
    contender's, the ones about to be withheld too. Nothing here is restamped or
    filled: a quote the venue did not send is simply not compared.

    * every contender holds every level of the group, once;
    * on a ladder each quote falls from rung to rung wherever the venue sent it;
    * on a podium every bid the venue sent takes its room in its rank and from its
      contender. An unsent bid takes none.
    """
    levels = {level for held in rungs.values() for level, _, _ in held}
    _require(None not in levels or len(levels) == 1, "mixed_levels")
    for held in rungs.values():
        mine = [level for level, _, _ in held]
        _require(len(set(mine)) == len(mine), "duplicate_rung")
        _require(set(mine) == levels, "missing_rung")
    cmp = key[6]
    if cmp == "eq":
        placed = defaultdict(dict)
        for eid, held in rungs.items():
            for level, market_id, option in held:
                bid = option["current_yes_bid"] if _sent(option.get("current_yes_bid")) else 0
                ask = option["current_yes_ask"] if _sent(option.get("current_yes_ask")) else bid
                sent = {**option, "current_yes_bid": bid, "current_yes_ask": ask}
                placed[eid][level] = (str(market_id), sent)
        _check_podium(entries, sorted(levels), placed)
    elif cmp:
        for held in rungs.values():
            for quote in _QUOTES:
                sent = [
                    option[quote]
                    for _, _, option in sorted(held, key=lambda rung: rung[0])
                    if _sent(option.get(quote))
                ]
                _check_curve([dict.fromkeys(_QUOTES, value) for value in sent], cmp)


def _claims_without_faults(key, entries, entities, now):
    """Each contender's own markets, every rung of them. One fault withholds the contender.

    Every market of every contender is read before anyone is left out, the ones of a
    contender already at fault too: a fault that refuses the group must refuse it
    wherever it sits. That is each leg's book, and the agreement of each market's two
    sides wherever both sent a quote.
    """
    reasons, rungs = defaultdict(set), defaultdict(list)
    for market, level, (eid,) in entries:
        reasons[eid].update(*_own_faults(market, now).values())
        yes = _align(_pair_as_far_as_sent(market), [eid], entities)[eid]
        # The side the table would print, as the venue sent it.
        printed = next(o for o in market["outcomes"] if o["id"] == yes["id"])
        rungs[eid].append((level, market["id"], printed))
    _as_sent_by_every_contender(key, entries, rungs)
    # A title either prints its contender's exact name or it does not. Where some of
    # the group's titles do, one that does not is not known to be the same claim.
    named = {
        eid: all(
            entities[eid]["canonical_name"] in m["name"] for m, _, (i,) in entries if i == eid
        )
        for eid in reasons
    }
    if any(named.values()):
        for eid, exact in named.items():
            if not exact:
                reasons[eid].add(_INEXACT)
    # The wording is the whole group's. Only a title without its name is excused from
    # it: a stale contender's title is still read with the rest.
    worded = [entry for entry in entries if _INEXACT not in reasons[entry[2][0]]]
    faults = {eid: _first_reason(found) for eid, found in reasons.items()}
    kept = [entry for entry in entries if faults[entry[2][0]] is None]
    legs = {
        eid: [o["id"] for m, _, (i,) in entries if i == eid for o in m["outcomes"]]
        for eid in faults
    }
    markets = {eid: [m["id"] for m, _, (i,) in entries if i == eid] for eid in faults}
    return kept, worded, faults, legs, markets


def _fields_without_faults(key, entries, entities, now):
    """Each venue field without the options that cannot be shown, in every field alike.

    A field the venue has proved exhaustive is one book: its total is checked over
    every option, so it cannot be judged with one missing and is never split. Every
    option of every field is read before any contender is left out.
    """
    reasons, legs, bound = defaultdict(set), defaultdict(list), []
    rungs = defaultdict(list)
    for market, level, subjects in entries:
        _require(
            not market_is_proved_exclusive_field(market["market_type"], market["market_metadata"]),
            "proved_field_is_one_book",
        )
        # The book before the options, as the readers' table reads them: a field whose
        # options are not options at all is refused there and never reaches `_align`.
        found = _own_faults(market, now)
        by_entity = _align(market, subjects, entities)
        bound.append((market, level, by_entity, found))
        for eid, option in by_entity.items():
            legs[eid].append(option["id"])
            reasons[eid].update(found.get(option["id"], ()))
            rungs[eid].append((level, market["id"], option))
    _as_sent_by_every_contender(key, entries, rungs)
    faults = {eid: _first_reason(found) for eid, found in reasons.items()}

    def without(left_out):
        return [
            (
                {**market, "outcomes": [o for eid, o in by_entity.items() if eid not in left_out]},
                level,
                [eid for eid in by_entity if eid not in left_out],
            )
            for market, level, by_entity, _found in bound
        ]

    # What is shown holds no contender at fault.
    kept = without({eid for eid, reason in faults.items() if reason is not None})
    return kept, entries, faults, legs, {eid: [] for eid in faults}


def _stage(key, entries, groups, rejected, entities, now, duplicate_legs, blocked_by, veto):
    """A refused group again, without the contenders whose own quotes or title failed.

    One stale quote among fifty-one contenders refused all fifty-one (#16673). The ones
    that are fresh, priced and exactly named are a comparison a person can review,
    provided nothing is claimed about the ones left out:

    * a contender is left out whole, every rung and rank of it, and only for a fault of
      its own: a stale quote, a missing price, a title without its exact name;
    * the sibling vetoes are the whole group's, as they were: an unbound sibling of any
      contender, withheld or not, stops the group, and so does a split curve or unit;
    * every rung and rank of every contender is read first: a crossed, wide, settled or
      closed market refuses the group wherever it sits and whatever order it came in;
    * a fault of its own excuses a contender from that one check and from no other. A
      stale quote is read on as if it were fresh, and an unsent one as far as the
      quotes that were sent go: a wide or crossed book, two sides that disagree, a
      curve that does not fall or a podium with no room still refuse the group. A
      quote the venue did send is never set aside because another one is missing;
    * the wording is the whole group's too, a stale contender's title included. Only
      a title without its name is excused from it;
    * every contender, the ones about to be left out too, holds every rung or rank
      once, and what the venues sent of the whole group must add up: each quote
      falling along a ladder, each rank's bids within one;
    * what is left passes every check a complete group passes, unchanged: the books,
      the curve, the podium's shared room, three contenders;
    * more contenders are compared than left out;
    * no column names a leader, because a contender with no usable price may be it;
    * the card says who was left out and why, and is never one of ``Replay.cards``.

    Raises ``Rejected`` when the group cannot be staged. A group in which no contender
    is at fault is refused for the reason it was refused the first time.
    """
    # The veto found over every contender. Only a wording that differs can be a title
    # without its name, and what is left is checked for that again below.
    _require(veto in (None, "mixed_wording"), veto)
    fields = entries[0][0]["market_type"] == "field"
    isolate = _fields_without_faults if fields else _claims_without_faults
    kept, worded, faults, legs, markets = isolate(key, entries, entities, now)
    # Two more things a table asks of every market before it prints one: that no option
    # of the group is filed under two markets, and that no two contenders share a name.
    # After the books are read, which refuse a market whose legs are not legs at all.
    for market, _level, _subjects in entries:
        _require(
            all(o.get("id") not in duplicate_legs for o in market.get("outcomes") or ()),
            "duplicate_leg",
        )
    named = [entities[eid]["canonical_name"] for eid in {i for _, _, ids in entries for i in ids}]
    _require(len(set(named)) == len(named), "ambiguous_name")
    left_out = {eid: reason for eid, reason in faults.items() if reason is not None}
    # A staged card always says who it left out. With nobody at fault there is none.
    _require(left_out, blocked_by)
    _require(len(faults) - len(left_out) > len(left_out), "mostly_withheld")
    # With every title but the nameless ones, the stale contenders' too. What is left
    # is fewer of the same titles on the same rungs, and reads no differently.
    again = _group_vetoes({**groups, key: worded}, rejected, entities).get(key)
    _require(again is None, again)
    card = _table(key, kept, entities, now, duplicate_legs)
    # A contender with no usable price may lead any column. Name no leader.
    card["field_highs"] = [None] * len(card["columns"])
    # Not the first refusal the readers' pass met, which depends on the order the
    # markets came in: the veto, or else the gate the withheld contenders failed.
    # Only a title without its name was left out and no veto spoke: the reason given.
    refused_by = veto or next(
        (gate for gate, reason in _WITHHELD_ALONE.items() if reason in left_out.values()),
        blocked_by,
    )
    # Which quotes the venue did not send, per contender: a blank bid beside a
    # probability is an incomplete quote and not a contender with no price.
    unsent = defaultdict(set)
    for market, _level, _subjects in entries:
        for option in market["outcomes"]:
            for eid in left_out:
                if option["id"] in legs[eid]:
                    unsent[eid].update(q for q in _QUOTES if not _sent(option.get(q)))
    card["review"] = dict(
        state="staged",
        blocked_by=refused_by,
        compared=len(faults) - len(left_out),
        # The whole comparison, before the table keeps the six rows it has room for.
        # Which six those are moves with the prices; the comparison is the same one,
        # and a review of it is asked for once (the Checker's case on #16973).
        compared_entity_ids=sorted(eid for eid, reason in faults.items() if reason is None),
        compared_market_ids=sorted({str(market["id"]) for market, _l, _s in kept}, key=int),
        withheld=[
            dict(
                entity_id=eid,
                name=entities[eid]["canonical_name"],
                reason=reason,
                unsent_quotes=[q for q in _QUOTES if q in unsent[eid]],
                market_ids=[str(x) for x in sorted(markets[eid])],
                outcome_ids=[str(x) for x in sorted(legs[eid])],
            )
            for eid, reason in sorted(left_out.items())
        ],
    )
    return card


def build_cu_comparisons(
    markets,
    entities,
    teams,
    *,
    as_of,
    reserved_market_ids,
    excluded_parents=(),
    stage_partial=False,
):
    """Return additional tables and disjoint primary rejection counts. Never modify inputs.

    ``stage_partial`` (#16673, off unless asked): a refused group is tried once more
    without the contenders whose own market failed, and what forms goes to
    ``Replay.staged`` for review. ``cards`` and every count are the same either way.
    """
    now = instant(as_of)
    if now is None:
        raise ValueError("as_of must include timezone")
    result = Replay()
    used = {str(x) for x in reserved_market_ids}
    groups = defaultdict(list)
    items = list(markets)
    ids = Counter(m.get("id") for m in items if _id(m.get("id")))
    venues = Counter(
        (m.get("source"), m.get("external_id"))
        for m in items
        if _text(m.get("source")) and _text(m.get("external_id"))
    )
    legs = Counter(
        o["id"]
        for m in items
        if isinstance(m.get("outcomes"), (list, tuple))
        for o in m["outcomes"]
        if isinstance(o, dict) and _id(o.get("id"))
    )
    duplicate_legs = {k for k, n in legs.items() if n != 1}
    rejected = list(excluded_parents)
    for m in items:
        try:
            _require(
                _id(m.get("id"))
                and ids[m["id"]] == 1
                and _text(m.get("source"))
                and _text(m.get("external_id"))
                and venues[m.get("source"), m.get("external_id")] == 1,
                "invalid_identity",
            )
            _require(str(m["id"]) not in used, "reserved")
            key, level, subjects = _bind(m, entities)
            groups[key].append((m, level, subjects))
        except Rejected as exc:
            result.market_rejections[str(exc)] += 1
            rejected.append(m)
    result.candidates = len(groups)
    vetoes = _group_vetoes(groups, rejected, entities) if groups else {}
    ambiguous = None
    refused = {}
    for key, entries in sorted(groups.items()):
        if key in vetoes:
            result.group_rejections[vetoes[key]] += 1
            refused[key] = vetoes[key]
            continue
        try:
            card = _table(key, entries, entities, now, duplicate_legs)
            _require(used.isdisjoint(card["market_ids"]), "reserved")
        except Rejected as exc:
            result.group_rejections[str(exc)] += 1
            refused[key] = str(exc)
            continue
        used.update(card["market_ids"])
        result.cards.append(card)
        if ambiguous is None:
            ambiguous = ambiguous_art_keys(entities)
        for row in card["rows"]:
            eid = row["entity_id"]
            kind = entities[eid]["kind"]
            result.displayed[kind] += 1
            if art := resolve_entity_art(eid, entities, teams, ambiguous=ambiguous):
                row["entity_art"] = art
                result.artwork[kind] += 1
    if not stage_partial:
        return result
    # A market binds to one group and a reserved one to none, so a staged card can
    # hold no market of a complete card. The replay checks that on every run.
    for key, blocked_by in sorted(refused.items()):
        try:
            card = _stage(
                key,
                groups[key],
                groups,
                rejected,
                entities,
                now,
                duplicate_legs,
                blocked_by,
                vetoes.get(key),
            )
        except Rejected as exc:
            result.staged_rejections[str(exc)] += 1
            continue
        if ambiguous is None:
            ambiguous = ambiguous_art_keys(entities)
        for row in card["rows"]:
            if art := resolve_entity_art(row["entity_id"], entities, teams, ambiguous=ambiguous):
                row["entity_art"] = art
        result.staged.append(card)
    return result

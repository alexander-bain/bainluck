"""Offline CU v2 replay for Discover. No serving path or profile generation.

The caller supplies independently reviewed bindings, separate from the catalog.
Each binds market_id, source, external_id, outcome_external_ids (complete
list of child tickers), title, subject_name and subject_ref
to a CU profile with verified=True and verified_at. A profile by itself cannot
establish which venue contract the subject belongs to. The caller must also
reserve all market IDs already shown by the existing comparison families.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.utils.cu_frame import sanitize_cu_frame
from app.utils.discover_comparison_inputs import (
    Record,
    identifier,
    instant,
    key,
    markets,
    probability,
    text,
)
from app.utils.discover_ladders import build_ladder_cards

_DAY = timedelta(days=1)
_AMOUNT = r"(0|[1-9][0-9]{0,8})(?:\.([0-9]{1,6}))?"
_MONTHS = "January February March April May June July August September October November December".split()


def _subject(row: Record, review: Record, now: datetime) -> tuple | None:
    """Require one grounded primary subject and an exact frozen binding."""
    profile = review.get("profile")
    if not isinstance(profile, Mapping):
        return None
    stamp = instant(profile.get("generated_at"))
    checked = instant(review.get("verified_at"))
    subjects = profile.get("subjects")
    tickers = review.get("outcome_external_ids")
    if (
        review.get("verified") is not True
        or not stamp
        or not checked
        or not now - _DAY < stamp <= checked <= now
        or review.get("source") != row.get("source")
        or review.get("external_id") != row.get("external_id")
        or review.get("title") != row.get("name")
        or not isinstance(tickers, list)
        or not all(text(t) for t in tickers)
        or Counter(tickers)
        != Counter(text(o.get("external_id")) for o in row["outcomes"])
        or profile.get("schema_version") != 2
        or profile.get("writer_rev") != 10
        or profile.get("frame_slot_drops") != {}
        or profile.get("frame_drop_reason", "missing") is not None
        # The writer adds "ladder" from child labels. It is admissible
        # only here, with independent venue, strike and curve validation.
        or profile.get("junk_flags") not in ([], ["ladder"])
        or not text(profile.get("geography"))
        or profile.get("subject_resolved") is not True
        or not isinstance(subjects, list)
        or len(subjects) != 1
        or not isinstance(subjects[0], Mapping)
    ):
        return None
    item = subjects[0]
    name, entity = item.get("name"), item.get("entity_id")
    if (
        not text(name)
        or name != text(name)
        or len(name) > 80
        or '"' in name
        or key(name) in {"other", "yes", "no"}
        or review.get("subject_name") != name
        or type(entity) is not int
        or entity <= 0
        or type(profile.get("subject_entity_id")) is not int
        or profile["subject_entity_id"] != entity
        or not (
            item.get("ref")
            == profile.get("subject_ref")
            == review.get("subject_ref")
            == f"entity:{entity}"
        )
        or ("subject_ref" in row and row["subject_ref"] != item.get("ref"))
        or ("subject_id" in row and str(row["subject_id"]) != str(entity))
        or item.get("type") != item.get("entity_kind")
        or item.get("match") != "registry_alias"
    ):
        return None
    return name, entity, item.get("type"), stamp


def _project(
    row: Record, profile: Record, name: str, kind: str
) -> tuple[dict, str] | None:
    """Check the unit, horizon and venue independently of the model.

    The strikes belong to the children. Preserve the exact quarter as
    well as CU's year. The series distinguishes views from streams.
    """
    frame = profile.get("frame")
    title = row.get("name")
    if not isinstance(frame, dict) or not text(title):
        return None
    raw = dict(frame)
    projected = dict(row)
    if frame.get("measure") == "revenue":
        suffix = re.fullmatch(
            r" revenue in (Q[1-4]) (20[0-9]{2})", title.removeprefix(name)
        )
        if not (
            title.startswith(name)
            and kind == "org"
            and row["category"] == "economics"
            and suffix
            and re.fullmatch(
                r"KX[A-Z]+REV-" + suffix[2][-2:] + suffix[1], row["external_id"]
            )
            and frame.get("horizon_kind") == "quarterly"
            and frame.get("window_date") == suffix[2]
            and frame.get("unit") is None
        ):
            return None
        period = suffix[1]
        # Quote the independently bound name for the standard multi-word parser.
        projected["name"] = f'"{name}"{suffix[0]}'
    elif frame.get("measure") == "daily_views":
        suffix = re.fullmatch(
            r": Highest daily view count \(([A-Za-z]+) (20[0-9]{2})\)",
            title.removeprefix(name),
        )
        if not (
            title.startswith(name)
            and ":" not in name
            and kind in ("org", "person")
            and row["category"] == "entertainment"
            and suffix
            and suffix[1] in _MONTHS
            and frame.get("horizon_kind") == "monthly"
            and frame.get("unit") in (None, "view")
        ):
            return None
        # This series settles the next month. Revalidate the normalized date
        # against the literal month and year that the writer saw.
        month = _MONTHS.index(suffix[1]) + 1
        end = datetime(int(suffix[2]) + int(month == 12), month % 12 + 1, 1, tzinfo=UTC)
        settlement = f"{end.year % 100:02}{_MONTHS[end.month - 1][:3].upper()}"
        if not re.fullmatch(r"KXYTVIEWSHIGH-[A-Z]+" + settlement, row["external_id"]):
            return None
        period = f"{suffix[1]} {suffix[2]}"
        raw["window_date"] = period
        projected["expiration_time"] = min(
            end, instant(row.get("expiration_time")) or end
        )
    else:
        return None
    clean, reason = sanitize_cu_frame(raw, title=title)
    if (
        reason
        or clean != frame
        or any(frame[k] is not None for k in ("value", "comparator"))
    ):
        return None
    return projected, period


def _matches_strike(row: Record, leg: Record) -> bool:
    """The venue ticker and displayed strike must denote the same amount."""
    ticker = text(leg.get("external_id"))
    prefix = row["external_id"] + "-"
    if ticker != leg.get("external_id") or not ticker.startswith(prefix):
        return False
    if row["category"] == "economics":
        label = re.fullmatch(r"Above \$" + _AMOUNT + r" billion", text(leg.get("name")))
        factor = 1000
    else:
        label = re.fullmatch("Above " + _AMOUNT + "M", text(leg.get("name")))
        factor = 1
    strike = re.fullmatch(_AMOUNT + "M", ticker[len(prefix) :])
    if not label or not strike:
        return False

    def amount(hit):
        return Decimal(hit[1] + "." + (hit[2] or "0"))

    return amount(label) * factor == amount(strike)


def _clocks(row: Record, stamp: datetime, now: datetime) -> tuple | None:
    volume = row.get("volume_24h")
    if type(volume) not in (int, float) or not 0 < volume < float("inf"):
        return None
    updates = []
    deadlines = [stamp + _DAY]
    for item in (row, *row["outcomes"]):
        for slot in (
            "resolution_date",
            "expiration_time",
            "close_time",
            "expires_at",
            "window_end",
        ):
            if item.get(slot) is not None:
                end = instant(item[slot])
                if not end or end <= now:
                    return None
                deadlines.append(end)
        if item is row:
            continue
        updated = instant(item.get("last_updated"))
        price = probability(item)
        bid, ask = item.get("current_yes_bid"), item.get("current_yes_ask")
        if (
            ("market_id" in item and str(item["market_id"]) != identifier(row))
            or not updated
            or not now - _DAY < updated <= now
            or price is None
            or bid is None
            or ask is None
            or not 0 < bid <= price <= ask < 1
            or ask - bid > 0.10 + 1e-12
            or not _matches_strike(row, item)
        ):
            return None
        updates.append(updated)
    oldest = min(updates)
    return oldest, min(oldest + _DAY, *deadlines)


def build_cu_ladders(
    rows: Iterable[Record],
    reviews: Iterable[Record],
    *,
    as_of: datetime,
    reserved_market_ids: Iterable[str | int],
) -> list[dict]:
    """Return only incremental shelf candidates. Never fill a missing review."""
    reserved = {str(mid) for mid in reserved_market_ids}
    by_id = defaultdict(list)
    for review in reviews:
        if isinstance(review, Mapping):
            by_id[str(review.get("market_id"))].append(review)
    items = [r for r in rows if isinstance(r, Mapping)]
    ids = Counter(map(identifier, items))
    contracts = Counter(text(r.get("external_id")) for r in items)
    legs = [
        o
        for r in items
        if isinstance(r.get("outcomes"), (list, tuple))
        for o in r["outcomes"]
        if isinstance(o, Mapping)
    ]
    leg_ids = Counter(map(identifier, legs))
    tickets = Counter(text(o.get("external_id")) for o in legs)
    groups = defaultdict(list)
    clocks = {}
    for row, now, scope in markets(items, as_of):
        mid = identifier(row)
        contract = text(row.get("external_id"))
        if (
            not re.fullmatch("[1-9][0-9]*", mid)
            or ids[mid] != 1
            or len(by_id.get(mid, ())) != 1
            or row.get("source") != "kalshi"
            or not contract
            or contracts[contract] != 1
            or row.get("market_type") != "quantity"
            or row.get("mutually_exclusive") is not False
            or any(
                leg_ids[identifier(o)] != 1 or tickets[text(o.get("external_id"))] != 1
                for o in row["outcomes"]
            )
        ):
            continue
        review = by_id[mid][0]
        subject = _subject(row, review, now)
        if not subject:
            continue
        name, entity, kind, stamp = subject
        profile = review["profile"]
        projection = _project(row, profile, name, kind)
        if not projection:
            continue
        projected, period = projection
        times = _clocks(projected, stamp, now)
        if not times:
            continue
        clocks[mid] = times
        frame = profile["frame"]
        group = (
            scope,
            frame["measure"],
            frame["horizon_kind"],
            frame["window_date"],
            period,
            key(profile.get("geography")),
        )
        groups[group].append((entity, key(name), projected))

    result = []
    for _, group in sorted(groups.items()):
        entities = Counter(e for e, _, _ in group)
        names = Counter(n for _, n, _ in group)
        unique = [
            r
            for e, n, r in group
            if entities[e] == names[n] == 1 and identifier(r) not in reserved
        ]
        # Use the same monotonicity, interpolation, scope and partition rules
        # as Discover. A bad rung rejects its whole parent.
        for card in build_ladder_cards(unique, as_of=as_of):
            times = [clocks[s["market_id"]] for s in card["rows"]]
            card["oldest_quote"] = min(t[0] for t in times).isoformat()
            card["expires_at"] = min(t[1] for t in times).isoformat()
            result.append(card)
    return result

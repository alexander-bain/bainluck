"""Write the private market snapshot that derived-card review reads (#16813, #14077).

Run from backend. From the database DATABASE_URL names, which is told to refuse writes:

  python scripts/export_derived_cu_snapshot.py --database --venue-rules \\
    --output /private/snapshot.json --rows-output /private/rows.json

Or offline, from the rows file such a run wrote. Prices age with the clock, and --as-of
with the as_of of the first receipt makes the first snapshot again:

  python scripts/export_derived_cu_snapshot.py --from-json /private/rows.json \\
    --output /private/again.json

The snapshot holds the open one-winner markets whose priced options all have a recorded
book, and the receipt counts why each other market was left out. Each name, probability
and percent is the one the market's own page prints. Beside them go the bid, the ask, the
hours since a poll last confirmed the price, the total before the site scaled the field to
100, and how many options have no price. A poor book is exported as it is: staging refuses
it by name. Behind a wide book the page also reads trades, which this command does not.

Staging also asks how a win that two names share counts. The database has no rules text,
so a market read there is held back (no_rules_text) until --venue-rules asks the venues'
public APIs for it. The rows file keeps their answers, and a replay asks nobody.

Both files hold real titles and prices. They are created once, readable by their owner
only, and never inside a git checkout. The terminal gets counts, and titles with
--show-titles. The exit code is 1 when the export was refused or held nothing. A database
is not read in busy hours (app/utils/busy_db_defer.py). On a private copy,
BUSY_DB_DEFER_HOURS_UTC=0-0 says there are none. Nothing here writes to a database,
serves, publishes or schedules.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any

REPO = Path(__file__).resolve().parents[2]
if __name__ == "__main__":
    sys.path.insert(0, str(REPO / "backend"))

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.models.models import FuturesMarket, FuturesOutcome
from app.routes.futures import _format_market_detail
from app.services.kalshi_api import KalshiAPIService
from app.services.polymarket_api import PolymarketAPIService
from app.utils.busy_db_defer import in_busy_window
from app.utils.duplicate_condition_outcomes import drop_duplicate_legs
from app.utils.futures_dated_trades import TRADE_OUTCOMES, marked_trade_outcome_ids
from app.utils.futures_liveness import VENUE_SETTLED_KEY
from app.utils.futures_price_screen import free_per_leg_withheld_outcome_ids
from app.utils.futures_unsupported_price import (
    market_is_proved_exclusive_field,
    row_carries_a_verdict,
)
from app.utils.graded_card import rendered_percent
from app.utils.kalshi_threshold_label import THRESHOLD_LABEL_KEY
from app.utils.ladder_monotonicity import cumulative_outcome_ladder
from app.utils.market_shape import (
    REL_COMPETITORS,
    REL_COMPLEMENTS,
    REL_RANGES,
    REL_UNKNOWN,
)
from app.utils.migration_lock_budget import psycopg2_url
from app.utils.outcome_display import (
    _allocate_whole_percents,
    is_field_outcome,
    is_placeholder_outcome_name,
    is_unbacked_leg,
    is_venue_floor_price,
)
from app.utils.superseded_name_twins import drop_superseded_name_twins

ROWS_SCHEMA = "derived-cu-rows/1"
_MARKETS_PER_READ = 200
_POLYMARKET_BATCH = 20
#: A venue that fails this many calls in a row is not asked again.
_FAILURES_IN_A_ROW = 3
#: The only parts of a market's metadata read here. The rest can be long and stays behind.
_METADATA = ("shape", VENUE_SETTLED_KEY, THRESHOLD_LABEL_KEY, TRADE_OUTCOMES)
#: How each database is told to refuse writes, how it confirms that, and how it is undone.
_READ_ONLY = {
    "postgresql": (
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
        ("SHOW transaction_read_only", "on"),
        None,
    ),
    "sqlite": (
        "PRAGMA query_only = ON",
        ("PRAGMA query_only", 1),
        "PRAGMA query_only = OFF",
    ),
}
#: A quote stamped this far ahead of our clock is new. Further ahead, nobody knows its age.
_CLOCK_SKEW_HOURS = 5 / 60
#: How a market's options relate when one of them wins, or when nobody has said.
_ONE_WINNER = {REL_COMPETITORS, REL_COMPLEMENTS, REL_RANGES, REL_UNKNOWN}
_POLITICAL = re.compile(r"politic|election|government")


class Excluded(ValueError):
    """One market stays out of the snapshot. The message is the reason the receipt counts."""


class ExportRefused(ValueError):
    """The whole export stops. The message names no market, price or address."""


# --- rows as the database holds them -----------------------------------------------

_Price = Annotated[float | None, Field(ge=0, le=1)]


class OptionRow(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    id: Annotated[int, Field(gt=0)]
    external_id: str | None
    name: str
    current_probability: _Price
    current_yes_bid: _Price
    current_yes_ask: _Price
    is_winner: bool | None
    resolution_source: str | None
    #: When a poll last confirmed the price, moved or not.
    last_updated: Annotated[AwareDatetime | None, Field(strict=False)]


class MarketRow(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    id: Annotated[int, Field(gt=0)]
    source: str
    #: The venue's own id for the event.
    external_id: str
    group_type: str | None
    name: str
    category: str | None
    llm_sport_category: str | None
    category_tags: list[Any] | None
    market_type: str | None
    market_metadata: dict[str, Any] | None
    mutually_exclusive: bool | None
    status: str
    #: The venue's text on how the market settles. The database has none, so a row read
    #: there starts with ``None``: not known, which is not the same as no rule.
    rules: str | None
    #: ``None`` when the market's own row already rules it out: its options are not read.
    outcomes: list[OptionRow] | None


def ruled_out(market: MarketRow) -> str | None:
    """Why this market can never be exported, judged without its options."""
    meta = market.market_metadata or {}
    if market.status != "open" or meta.get(VENUE_SETTLED_KEY):
        return "not_open"
    if market.group_type == "polymarket_sub_market":
        return "sub_market"
    shape = meta.get("shape") or {}
    if not isinstance(shape, dict):
        return "unusable_row"
    if (
        # The column defaults to true, so the shape is asked as well.
        market.mutually_exclusive is not True
        or str(shape.get("expected_winners") or 1).strip() != "1"
        or str(shape.get("outcome_relation") or REL_UNKNOWN) not in _ONE_WINNER
    ):
        return "not_mutually_exclusive"
    return None


# --- how a shared win counts -------------------------------------------------------

#: Any of these can mean two names at the top. A sentence that has one must be read.
_SHARED_WIN = re.compile(
    r"\b(?:ties?|tied|tying|tie-?break\w*|dead[- ]heats?|draws?|drawn|level|co-\w+|joint\w*|"
    r"shar(?:e|es|ed|ing)|split\w*|equal\w*|alphabet\w*|multiple|several|both|more than one|"
    r"(?:one|two) or more|winners|single|sole|outright|alongside|together|simultaneous\w*|"
    r"50[-/ ]50|fraction\w*|pro[- ]rata|divid\w*)\b",
    re.IGNORECASE,
)
_IF_SHARED = (
    r"(?:In (?:case|the event) of a tie(?: for the winner)?|If still tied|If a tie still persists|"
    r"If multiple \w+ are (?:announced|declared winners?)|"
    r"If two or more \w+ share the same ranking),?(?: then)?"
)
_TITLED = r"(?:[A-Z0-9][\w.'-]*|da|de|of|the|and)"
_OFFICIAL_RESULT = re.compile(
    rf"{_IF_SHARED} (?:this market will resolve according to the official winner as determined by "
    rf"{_TITLED}(?: {_TITLED})* rules|ties will be broken according to the official tie-breaking "
    rf"procedures of {_TITLED}(?: {_TITLED})*)\."
)
_FIRST_BY_NAME = re.compile(
    rf"{_IF_SHARED} (?:this market will resolve (?:to|in favor of) the (?:nominated |tied )?\w+ "
    r"whose (?:listed )?(?:last |team )?(?:name|title) comes first "
    r"(?:alphabetically|in alphabetical order)|"
    r"ties will be broken alphabetically by the \w+'s name as listed in this market)\."
)


def _sentences(text: str) -> list[str]:
    parts = re.split(
        r"\n+|(?<=[.!?])\s+|(?<=[.!?][\"'\u201d)])\s+", text.replace("\u2019", "'")
    )
    return [" ".join(part.split()) for part in parts if part.strip()]


def shared_win(rules: str) -> str | None:
    """How a win that two names share counts, in the words staging knows.

    ``None``: the market has no rule of its own and follows the official result. Any rule
    that is not read word for word is ``another_rule``, which staging refuses.
    """
    about = [s for s in _sentences(rules) if _SHARED_WIN.search(s)]
    by_name = [s for s in about if _FIRST_BY_NAME.fullmatch(s)]
    if not all(s in by_name or _OFFICIAL_RESULT.fullmatch(s) for s in about):
        return "another_rule"
    return "first_alphabetically" if by_name else None


# --- one market --------------------------------------------------------------------


def _page_rows(market: MarketRow) -> list[dict[str, Any]]:
    """The options as the market's own page serves them.

    That is ``normalize_display_probs`` over the whole field, after every rule that takes
    an option or its price off the page.
    """
    stored = FuturesMarket(**market.model_dump(exclude={"rules", "outcomes"}))
    stored.outcomes = [FuturesOutcome(**o.model_dump()) for o in market.outcomes]
    withheld = free_per_leg_withheld_outcome_ids(stored)
    page = _format_market_detail(stored, unsupported_price_outcome_ids=withheld)
    return page["outcomes"]


def _without_repeats(market: MarketRow) -> list[OptionRow]:
    """The options the page starts from: one row per condition, no replaced legs."""
    return drop_superseded_name_twins(
        drop_duplicate_legs(market.outcomes, lambda o: o.external_id),
        name_of=lambda o: o.name,
        external_id_of=lambda o: o.external_id,
        is_winner_of=lambda o: o.is_winner,
        resolution_source_of=lambda o: o.resolution_source,
    )


def _check_undecided(market: MarketRow, options: Sequence[OptionRow]) -> None:
    if any(is_unbacked_leg(o.external_id) for o in options):
        raise Excluded("option_without_venue_id")
    if any(o.is_winner or row_carries_a_verdict(o.resolution_source) for o in options):
        raise Excluded("graded_option")
    if any(o.resolution_source for o in options):
        raise Excluded("retracted_grade")
    if marked_trade_outcome_ids(market):
        raise Excluded("dated_trade_price")


def _topic(market: MarketRow) -> str:
    """The label staging checks a title against. A political one anywhere wins."""
    labels = [market.llm_sport_category, market.category, *(market.category_tags or ())]
    words = [label.strip().lower() for label in labels if isinstance(label, str)]
    for word in words:
        if _POLITICAL.search(word):
            return word
    topic = next((word for word in words[:2] if word and word != "other"), "other")
    # Our own word for the topic venues call "culture", which is the one staging knows.
    return "culture" if topic == "entertainment" else topic


def _age_hours(option: OptionRow, as_of: datetime) -> float | None:
    if option.last_updated is None:
        return None
    age = (as_of - option.last_updated).total_seconds() / 3600
    if age < -_CLOCK_SKEW_HOURS:
        raise Excluded("future_quote_time")
    return round(max(age, 0.0), 6)


def _option(row: dict[str, Any], stored: OptionRow, as_of: datetime) -> dict[str, Any]:
    """What the page prints for one option, with the book and the age behind it."""
    price, percent = row["probability"], None
    bid, ask = stored.current_yes_bid, stored.current_yes_ask
    age = _age_hours(stored, as_of)
    if price is not None:
        if bid is None and ask is None:
            raise Excluded("no_book")
        if age is None:
            raise Excluded("no_quote_time")
        percent = row.get("rendered_percent", rendered_percent(price))
    told = {
        "id": stored.id,
        "name": row["name"],
        "probability": price,
        "rendered_percent": percent,
    }
    if "kalshi_no_bid" in row:
        told["kalshi_no_bid"] = row["kalshi_no_bid"]
    hidden = price is None and stored.current_probability is not None
    if hidden and not row.get("kalshi_no_bid"):
        told["withheld"] = True
    return {**told, "bid": bid, "ask": ask, "quote_age_hours": age}


def _percents_told(
    rows: Sequence[dict[str, Any]], raw: Mapping[int, float]
) -> list[int]:
    """The percents staging works out again from the served numbers alone."""
    served = [row["probability"] for row in rows]
    booked = any("kalshi_no_bid" in row for row in rows)
    floors = [not booked and is_venue_floor_price(raw[row["id"]]) for row in rows]
    divided = "rendered_percent" in rows[0]
    total = math.fsum(p for p, floor in zip(served, floors, strict=True) if not floor)
    points = 100
    if abs(total - 1) > len(rows) * 5e-9 + 1e-12 or (any(floors) and not divided):
        if not booked:
            return [rendered_percent(p) for p in served]
        points = math.floor(total * 100 + 1e-10)
    exact = [0.0 if floor else p * 100 for p, floor in zip(served, floors, strict=True)]
    return _allocate_whole_percents(
        list(rows), exact, floors, points, prefer_larger_on_tie=points < 100
    )


def build_market(row: Mapping[str, Any], *, as_of: datetime) -> dict[str, Any]:
    """One market in the format staging reads, or :class:`Excluded` with the reason."""
    try:
        market = MarketRow.model_validate(row)
    except ValidationError:
        raise Excluded("unusable_row") from None
    if reason := ruled_out(market):
        raise Excluded(reason)
    held = market.outcomes
    if held is None or len({o.id for o in held}) != len(held):
        raise Excluded("unusable_row")

    options = _without_repeats(market)
    _check_undecided(market, options)
    stored = {o.id: o for o in options if not is_placeholder_outcome_name(o.name)}
    try:
        page = _page_rows(market)
    except Exception as error:  # one market's page must not stop the others
        raise Excluded("page_failed") from error
    if cumulative_outcome_ladder(page, dates=True, question=market.name):
        raise Excluded("not_mutually_exclusive")
    if {r["id"] for r in page} != stored.keys():
        raise Excluded("option_not_on_page")

    # An "Other" with no price is nobody's contender: flagged, and never listed as one.
    listed = [
        r
        for r in page
        if r["probability"] is not None or not is_field_outcome(r["name"])
    ]
    catchall = len(listed) < len(page)
    raw = {
        r["id"]: stored[r["id"]].current_probability
        for r in listed
        if r["probability"] is not None
    }
    if len(listed) < 2:
        raise Excluded("too_few_options")
    if not raw:
        raise Excluded("no_priced_option")
    outcomes = [_option(r, stored[r["id"]], as_of) for r in listed]

    unpriced = len(listed) - len(raw) + len(options) - len(stored)
    if not unpriced and _percents_told(listed, raw) != [
        o["rendered_percent"] for o in outcomes
    ]:
        raise Excluded("percents_not_told")
    # Asked last, so that this reason means the market lacks nothing else.
    if not (market.rules or "").strip():
        raise Excluded("no_rules_text")
    return {
        "id": market.id,
        "name": market.name,
        "domain": _topic(market),
        "status": market.status,
        "mutually_exclusive": True,
        "raw_mass": round(math.fsum(raw.values()), 6),
        "unpriced_options": unpriced,
        "unpriced_catchall": catchall,
        "shared_win": shared_win(market.rules),
        "outcomes": outcomes,
    }


def build_snapshot(
    rows: Iterable[Mapping[str, Any]], *, as_of: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The snapshot and its receipt. The receipt holds counts only."""
    snapshot, receipt, _ = _build(rows, as_of)
    return snapshot, receipt


def _build(
    rows: Iterable[Mapping[str, Any]], as_of: datetime
) -> tuple[dict[str, Any], dict[str, Any], dict[str, list[Any]]]:
    markets: list[dict[str, Any]] = []
    excluded: Counter[str] = Counter()
    titles: dict[str, list[Any]] = defaultdict(list)
    noted = Counter(
        one_winner_proved=0,
        unpriced_catchall=0,
        unpriced_options=0,
        reserved_slots=0,
        shared_win_rule=0,
    )
    seen: set[Any] = set()
    read = 0
    for row in rows:
        read += 1
        try:
            market = build_market(row, as_of=as_of)
            if market["id"] in seen:
                raise Excluded("unusable_row")
        except Excluded as reason:
            excluded[str(reason)] += 1
            titles[str(reason)].append(row.get("name"))
            continue
        seen.add(market["id"])
        markets.append(market)
        titles["exported"].append(market["name"])
        noted["one_winner_proved"] += market_is_proved_exclusive_field(
            row["market_type"], row["market_metadata"]
        )
        noted["unpriced_catchall"] += market["unpriced_catchall"]
        noted["unpriced_options"] += market["unpriced_options"] > 0
        noted["shared_win_rule"] += market["shared_win"] is not None
        noted["reserved_slots"] += any(
            is_placeholder_outcome_name(o["name"]) for o in row["outcomes"]
        )
    receipt = {
        "as_of": as_of.isoformat(),
        "markets_read": read,
        "exported": len(markets),
        "excluded": dict(sorted(excluded.items())),
        "exported_with": dict(noted),
    }
    return {"markets": markets}, receipt, dict(titles)


# --- reading a database ------------------------------------------------------------


@contextmanager
def read_only(session: Session) -> Iterator[None]:
    """One transaction the database itself refuses to write in, always rolled back."""
    # Unsaved objects open a transaction too.
    if session.in_transaction():
        raise ExportRefused("the session already holds work of its own")
    commands = _READ_ONLY.get(session.get_bind().dialect.name)
    if commands is None:
        raise ExportRefused("this kind of database has no read-only mode here")
    begin, (question, confirmed), undo = commands
    try:
        session.execute(text(begin))
        if session.scalar(text(question)) != confirmed:
            raise ExportRefused("the database did not confirm that it is read-only")
        yield
    finally:
        session.rollback()
        if undo:
            session.execute(text(undo))
            session.rollback()


def _plain(row: Mapping[str, Any]) -> dict[str, Any]:
    """A database row as JSON holds it. A time without a zone is UTC, as everywhere here."""
    plain = {}
    for key, value in row.items():
        if isinstance(value, Decimal):
            value = float(value)
        elif isinstance(value, datetime):
            value = (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
        elif key == "market_metadata" and isinstance(value, dict):
            value = {name: value[name] for name in _METADATA if name in value}
        plain[key] = value
    return plain


def read_rows(
    session: Session, *, stop: Callable[[], bool] = lambda: False
) -> list[dict[str, Any]]:
    """Every open market with its options, from one instant, in pages by id.

    A market its own row rules out comes back without options, so that it is counted and
    its options are never read. ``stop`` is asked before each page.
    """
    market_columns = [
        getattr(FuturesMarket, name)
        for name in MarketRow.model_fields
        if name not in ("rules", "outcomes")
    ]
    option_columns = [getattr(FuturesOutcome, n) for n in OptionRow.model_fields]
    markets: list[dict[str, Any]] = []
    last = 0
    with read_only(session):
        if session.get_bind().dialect.name == "postgresql":
            session.execute(text("SET LOCAL statement_timeout = '15s'"))
        while True:
            if stop():
                raise ExportRefused("the database is busy at this hour")
            page = [
                {**_plain(row), "rules": None, "outcomes": None}
                for row in session.execute(
                    select(*market_columns)
                    .where(FuturesMarket.status == "open", FuturesMarket.id > last)
                    .order_by(FuturesMarket.id)
                    .limit(_MARKETS_PER_READ)
                ).mappings()
            ]
            if not page:
                return markets
            last = page[-1]["id"]
            wanted = {row["id"]: row for row in page if not _ruled_out(row)}
            for row in wanted.values():
                row["outcomes"] = []
            for option in session.execute(
                select(FuturesOutcome.market_id, *option_columns)
                .where(FuturesOutcome.market_id.in_(list(wanted)))
                .order_by(FuturesOutcome.market_id, FuturesOutcome.id)
            ).mappings():
                plain = _plain(option)
                wanted[plain.pop("market_id")]["outcomes"].append(plain)
            markets.extend(page)


async def read_rows_async(session: Any, **options: Any) -> list[dict[str, Any]]:
    """:func:`read_rows` for an ``AsyncSession``."""
    return await session.run_sync(read_rows, **options)


def _ruled_out(row: Mapping[str, Any]) -> bool:
    try:
        return ruled_out(MarketRow.model_validate(row)) is not None
    except ValidationError:
        return True


def _read_database() -> list[dict[str, Any]]:
    address = os.environ.get("DATABASE_URL", "").strip()
    if not address:
        raise ExportRefused("DATABASE_URL is not set")
    if in_busy_window():
        raise ExportRefused("the database is busy at this hour")
    url = make_url(psycopg2_url(address))
    options: dict[str, Any] = {}
    if url.get_backend_name() == "postgresql":
        options["connect_timeout"] = 10
        if url.host not in (None, "", "localhost", "127.0.0.1", "::1"):
            options["sslmode"] = "require"
    engine = create_engine(url, poolclass=NullPool, connect_args=options)
    try:
        with Session(engine) as session:
            return read_rows(session, stop=in_busy_window)
    finally:
        engine.dispose()


# --- asking the venues for their rules ---------------------------------------------


def _rules_text(options: Sequence[Any], *more: Any) -> str | None:
    """Every different sentence in an event's rules. ``None`` when an option came without."""
    if not options or not all(
        isinstance(text, str) and text.strip() for text in options
    ):
        return None
    texts = [*(text for text in more if isinstance(text, str)), *options]
    return "\n".join(dict.fromkeys(line for text in texts for line in _sentences(text)))


async def _ask_polymarket(
    api: PolymarketAPIService, ids: list[str]
) -> dict[str, str | None]:
    events = await api.get_events_by_ids(ids)
    return {
        str(event.get("id")): _rules_text(
            [market.get("description") for market in event.get("markets") or ()],
            event.get("description"),
        )
        for event in events
    }


async def _ask_kalshi(api: KalshiAPIService, ids: list[str]) -> dict[str, str | None]:
    (ticker,) = ids
    event = await api.get_event(ticker)
    markets = event["markets"] if event else ()
    return {
        ticker: _rules_text(
            [market.get("rules_primary") for market in markets],
            *(market.get("rules_secondary") for market in markets),
        )
    }


async def read_venue_rules(
    rows: Iterable[dict[str, Any]], *, as_of: datetime
) -> dict[str, int]:
    """Fill in ``rules`` from the venues' public pages, where a market lacks only those.

    A market whose venue has no answer keeps ``None`` and stays out of the snapshot.
    """
    lacking: dict[str, dict[str, dict[str, Any]]] = {"polymarket": {}, "kalshi": {}}
    for row in rows:
        try:
            build_market(row, as_of=as_of)
        except Excluded as reason:
            if str(reason) == "no_rules_text" and row["source"] in lacking:
                lacking[row["source"]][row["external_id"]] = row
    read = failed = 0
    for source, client, size, ask in (
        ("polymarket", PolymarketAPIService, _POLYMARKET_BATCH, _ask_polymarket),
        ("kalshi", KalshiAPIService, 1, _ask_kalshi),
    ):
        ids = sorted(lacking[source])
        in_a_row = 0
        api = client()
        try:
            for start in range(0, len(ids), size):
                try:
                    answers = await ask(api, ids[start : start + size])
                except (httpx.HTTPError, ValueError):
                    failed += 1
                    in_a_row += 1
                    if in_a_row == _FAILURES_IN_A_ROW:
                        break
                    continue
                in_a_row = 0
                for event_id, text in answers.items():
                    if text and event_id in lacking[source]:
                        lacking[source][event_id]["rules"] = text
                        read += 1
        finally:
            await api.close()
    needed = sum(len(events) for events in lacking.values())
    return {"needed": needed, "read": read, "failed_calls": failed}


# --- files -------------------------------------------------------------------------


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("duplicate key")
    return found


def _no_constant(name: str) -> None:
    raise ValueError(name)


def _read_file(path: Path) -> list[dict[str, Any]]:
    try:
        held = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_keys,
            parse_constant=_no_constant,
        )
    except (OSError, ValueError):
        raise ExportRefused("the rows file could not be read as JSON") from None
    if (
        not isinstance(held, dict)
        or held.keys() != {"schema", "markets"}
        or held["schema"] != ROWS_SCHEMA
        or not isinstance(held["markets"], list)
        or not all(isinstance(row, dict) for row in held["markets"])
    ):
        raise ExportRefused(f"the rows file is not in the {ROWS_SCHEMA} format")
    return held["markets"]


def _check_new_file(path: Path) -> None:
    folder = path.resolve().parent
    if any(p == REPO or (p / ".git").exists() for p in (folder, *folder.parents)):
        raise ExportRefused("the output must be outside every git checkout")
    if not folder.is_dir() or os.path.lexists(path):
        raise ExportRefused("the output must be a new file in a folder that exists")


def _write_private(path: Path, payload: Mapping[str, Any]) -> None:
    content = json.dumps(payload, indent=1, allow_nan=False)
    with open(
        path,
        "x",
        encoding="utf-8",
        opener=lambda name, flags: os.open(name, flags, 0o600),
    ) as out:
        out.write(content + "\n")


def _instant(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise ValueError("no UTC offset")
    return moment


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--from-json", type=Path, metavar="ROWS")
    source.add_argument("--database", action="store_true", help="read DATABASE_URL")
    parser.add_argument(
        "--venue-rules",
        action="store_true",
        help="ask each venue's public API how the markets that lack only their rules settle",
    )
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--rows-output", type=Path, help="also write the rows read, for a replay"
    )
    parser.add_argument(
        "--as-of",
        type=_instant,
        help="measure the age of each price in a rows file at this instant and not now",
    )
    parser.add_argument("--show-titles", action="store_true")
    args = parser.parse_args(argv)
    if args.as_of and args.database:
        parser.error("--as-of needs --from-json: a database is read now")
    try:
        for path in filter(None, (args.output, args.rows_output)):
            _check_new_file(path)
        rows = _read_database() if args.database else _read_file(args.from_json)
        asked = None
        if args.venue_rules:
            now = args.as_of or datetime.now(UTC)
            asked = asyncio.run(read_venue_rules(rows, as_of=now))
        snapshot, receipt, titles = _build(rows, args.as_of or datetime.now(UTC))
        if args.rows_output:
            _write_private(args.rows_output, {"schema": ROWS_SCHEMA, "markets": rows})
        if snapshot["markets"]:
            _write_private(args.output, snapshot)
    except ExportRefused as reason:
        print(f"Export refused: {reason}.", file=sys.stderr)
        return 1
    except (SQLAlchemyError, OSError) as error:
        # A driver's message can hold the address, the account or a row.
        print(f"Export failed: {type(error).__name__}.", file=sys.stderr)
        return 1
    receipt["clock"] = "fixed" if args.as_of else "now"
    if asked is not None:
        receipt["venue_rules"] = asked
    if args.show_titles:
        receipt["titles"] = titles
    print(json.dumps(receipt, indent=1))
    return 0 if snapshot["markets"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

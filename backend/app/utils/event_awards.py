"""Awards-ceremony adapter for the Event Concept framework — L2-87 (B6).

An awards ceremony (Oscars / Emmys / Grammys / Tonys) IS an event concept whose
children are N CO-EQUAL category winners (Best Picture, Best Director, …) with no
single "overall winner" — design §6. It fits the SAME event-group primitive as a
UFC card (`primary.kind == "co_equal_list"`): the difference is the co-equal list
is CATEGORIES (each a multi-nominee market), not two-sided fights.

Data reality (verified live 2026-07-12): every award category is its own Kalshi
market whose ticker encodes ceremony + category + edition, e.g.
``KXOSCARPIC-27`` (Best Picture, 2027 Oscars, 34 nominee outcomes),
``KXEMMYDSERIES-26SEP14`` (Outstanding Drama Series, 2026 Emmys),
``KXTONYAWARDS-26BM`` (Best Musical), ``KXGRAMAOTY`` (Album of the Year).
Nomination markets (``KXOSCARNOM*``, ``KXEMMYNOMS*``, ``KXGRAMMYNOM*``) and
novelty markets ("Who will attend the Oscars?") ride along as props.

The adapter is a small per-ceremony config over generic, unit-tested helpers plus a
`build_event` that emits the same envelope the /event page already renders — so
categories render as co-equal children (MatchupsRail) with a nominations/props
section (EventProps) and NO frontend change. The marquee category (Best Picture /
Drama Series / Album of the Year / Best Musical) becomes the head-to-head hero
(TwoSidedTimeline), mirroring a card's "main event".

Honest v1 limitations (design §6 said "fast-follow", so this is deliberately thin):
  * Category completion is independent: only that category's assigned status or
    authoritative outcome grade settles it. The adapter has no authoritative
    full-ceremony completion signal, so the parent phase stays unknown. Prices
    and resolution deadlines never announce a result or complete the ceremony.
    The placeholder is NEVER published as the ceremony date (`ceremony_end_date`).
  * MatchupsRail shows the top-2 nominees per category (no "+N more"); a 10-nominee
    Best Picture shows its two frontrunners. A richer awards section is a later,
    additive frontend change.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.utils.futures_market_snapshot import concept_price_observed_at_iso
from app.utils.settled_price import SETTLED_SOURCE
from app.utils.settledness import (
    market_assigned_settled,
    settled_under_assigned_state,
)

# The 69th ceremony's pre-nomination Polymarket boards and Kalshi nominee fields.
# Ruling 145 keeps the contracts separate because they settle a tie differently.
_GRAMMY_SONG_OF_THE_YEAR = "KXGRAMMY-SOTY69"
GRAMMY_NOMINEE_FIELDS = {
    "805148": "KXGRAMBNA-69",
    "805158": _GRAMMY_SONG_OF_THE_YEAR,
    "805159": "KXGRAMMY-ROTY69",
    "805160": "KXGRAMAOTY-69",
}
_GRAMMY_PRE_NOMINATION_BOARDS = {
    ticker: external_id for external_id, ticker in GRAMMY_NOMINEE_FIELDS.items()
}
GRAMMY_TIE_LABEL = "Tie (co-winners)"
_GRAMMY_TRAILING_NOTE = re.compile(r"(?:\s*(?:\([^()]*\)|\[[^\[\]]*\]))+$")
_GRAMMY_SONG_NOMINEES = frozenset({
    "berghain",
    "choosin' texas",
    "the cure",
    "hate that i made you love me",
    "i knew it, i knew you",
    "man i need",
    "risk it all",
    "where is my husband!",
})


def is_grammy_general_field_market(market: Any) -> bool:
    source = getattr(market, "source", None)
    external_id = getattr(market, "external_id", None)
    return (source == "kalshi" and external_id in _GRAMMY_PRE_NOMINATION_BOARDS) or (
        source == "polymarket" and external_id in GRAMMY_NOMINEE_FIELDS
    )


def is_grammy_tie(name: str) -> bool:
    return name.strip().casefold() in {"tie", GRAMMY_TIE_LABEL.casefold()}


def is_grammy_graded_loss(
    is_winner: bool | None,
    resolution_source: str | None,
    probability: float | Decimal | None,
) -> bool:
    from app.utils.graded_out_field_legs import TERMINAL_LOSER_CEILING

    return (
        is_winner is False
        and resolution_source == SETTLED_SOURCE
        and (probability is None or float(probability) < TERMINAL_LOSER_CEILING)
    )


def _grammy_name_key(name: str) -> str:
    text = unicodedata.normalize("NFKC", name).casefold().replace("’", "'")
    return " ".join(text.split()).replace(" – ", " - ").replace(" — ", " - ")


def _grammy_song_title_key(name: str) -> str:
    return _GRAMMY_TRAILING_NOTE.sub("", _grammy_name_key(name)).rstrip()

def is_grammy_song_of_the_year(market: Any) -> bool:
    source = getattr(market, "source", None)
    external_id = getattr(market, "external_id", None)
    return (
        (source == "polymarket" and GRAMMY_NOMINEE_FIELDS.get(external_id) == _GRAMMY_SONG_OF_THE_YEAR)
        or (source == "kalshi" and external_id == _GRAMMY_SONG_OF_THE_YEAR)
    )


def is_grammy_song_contender(name: str | None, source: str) -> bool:
    if not name:
        return False
    if _grammy_song_title_key(name) in _GRAMMY_SONG_NOMINEES:
        return True
    if source == "polymarket":
        title, separator, artist = _grammy_name_key(name).rpartition(" - ")
        return bool(separator and artist and _grammy_song_title_key(title) in _GRAMMY_SONG_NOMINEES)
    return source == "kalshi" and is_grammy_tie(name)


def append_grammy_out_rows(
    outcomes: list[dict],
    retired: Iterable[dict],
    *,
    match_artist_suffix: bool = False,
) -> None:
    """Keep the selected board's row when an earlier award board repeats it."""
    names = {_grammy_name_key(row["name"]) for row in outcomes}
    for row in retired:
        if row.get("is_out") is not True:
            continue
        name = _grammy_name_key(row["name"])
        # The earlier Polymarket titles often end in " - Artist". A shortened
        # title only matches a name already present in this award's field.
        title, separator, artist = name.rpartition(" - ")
        if name in names or (
            match_artist_suffix and separator and artist and title in names
        ):
            continue
        outcomes.append(row)
        names.add(name)


async def grammy_nominee_fields(
    db: AsyncSession, markets: Iterable[Any], *, available: Iterable[Any] | None = None,
) -> dict[int, Any]:
    """Find complete nominee boards for the requested pre-nomination markets."""
    tickers = {
        market.id: GRAMMY_NOMINEE_FIELDS[market.external_id]
        for market in markets
        if getattr(market, "source", None) == "polymarket"
        and getattr(market, "external_id", None) in GRAMMY_NOMINEE_FIELDS
    }
    if not tickers:
        return {}

    from app.utils.outcome_display import is_field_outcome, is_placeholder_outcome_name

    expected_tickers = set(tickers.values())
    if available is None:
        from app.models import FuturesMarket, FuturesOutcome

        statement = (
            select(FuturesMarket)
            .options(
                selectinload(FuturesMarket.sport),
                selectinload(FuturesMarket.outcomes).selectinload(FuturesOutcome.team),
            )
            .where(
                FuturesMarket.source == "kalshi",
                FuturesMarket.external_id.in_(expected_tickers),
                FuturesMarket.status.in_(("open", "resolved")),
            )
        )
        available = (await db.execute(statement)).scalars()
    found = {}
    for market in available:
        if (
            market.source != "kalshi" or market.external_id not in expected_tickers
            or market.status not in ("open", "resolved")
        ):
            continue
        song_field = market.external_id == _GRAMMY_SONG_OF_THE_YEAR
        nominees = set()
        for outcome in market.outcomes:
            name = (outcome.name or "").strip()
            if (
                not name
                or is_grammy_tie(name)
                or is_field_outcome(name)
                or is_placeholder_outcome_name(name)
            ):
                continue
            # Search can pass an already loaded board. Read its loaded grade
            # without fetching a deferred field in the middle of selection.
            values = getattr(outcome, "__dict__", {})
            if market.status == "open" and is_grammy_graded_loss(
                values.get("is_winner"),
                values.get("resolution_source"),
                values.get("current_probability"),
            ):
                continue
            nominees.add(_grammy_song_title_key(name) if song_field else _grammy_name_key(name))
        if song_field:
            if nominees == _GRAMMY_SONG_NOMINEES:
                found[market.external_id] = market
            continue
        if len(nominees) == 8 or (market.status == "resolved" and len(nominees) > 8):
            found[market.external_id] = market
    return {market_id: found[ticker] for market_id, ticker in tickers.items() if ticker in found}


async def grammy_pre_nomination_board(db: AsyncSession, market: Any) -> Any:
    """Fetch the board that can supply confirmed Out rows for a nominee field."""
    if getattr(market, "source", None) != "kalshi":
        return None
    external_id = _GRAMMY_PRE_NOMINATION_BOARDS.get(getattr(market, "external_id", None))
    if external_id is None:
        return None

    from app.models import FuturesMarket, FuturesOutcome

    result = await db.execute(
        select(FuturesMarket)
        .options(
            selectinload(FuturesMarket.sport),
            selectinload(FuturesMarket.outcomes).selectinload(FuturesOutcome.team),
        )
        .where(FuturesMarket.source == "polymarket", FuturesMarket.external_id == external_id)
    )
    return result.scalar_one_or_none()


def prefer_grammy_nominee_fields(
    markets: list[Any], replacements: dict[int, Any]
) -> list[Any]:
    """Substitute the matched field once while keeping the existing list order."""
    if not replacements:
        return markets
    nominee_ids = {market.id for market in replacements.values()}
    seen = set()
    preferred = []
    for choice in markets:
        market = replacements.get(choice.id, choice)
        if market.id in nominee_ids and market.id in seen:
            continue
        preferred.append(market)
        seen.add(market.id)
    return preferred


# Day-of-year on which a Kalshi award market resolves when the ceremony has no
# published date: the exchange's end-of-year backstop, not a schedule (gotcha #14)
# or a ceremony-completion signal.
_PLACEHOLDER_RESOLUTION_DAY = (12, 31)

# A category winner market names an award category. Nomination + novelty markets
# are excluded from this by the checks in `classify_market`.
_CATEGORY_NAME_RE = re.compile(
    r"\bbest\b|\baward for\b|\bwinner\b|\boutstanding\b", re.IGNORECASE
)

# A question asking whether someone GETS nominated ("Will X be nominated for Best
# Actress?") is a nomination market even though it names a "Best" category (#11336).
# Verb-phrase only: an adjectival "a nominated film" / "most-nominated" or a post-noun
# "a film nominated for X" in a winner question stays a winner category, so a bare
# "nominated for" counts only when it opens the title. \b keeps "denominated" out.
_NOMINATED_RE = re.compile(
    r"\b(?:be|get|gets|got|is|are)\s+(?:[a-z]+-)?nominated\b|^\s*nominated\s+for\b",
    re.IGNORECASE,
)
# The same verb phrase inside a "that/which" relative clause describes a noun ("a film
# that is nominated for 10+ Oscars win Best Picture?"), so it is removed before the check.
_RELATIVE_NOMINATED_RE = re.compile(
    r"\b(?:that|which)\s+(?:be|get|gets|got|is|are)\s+(?:[a-z]+-)?nominated\b",
    re.IGNORECASE,
)

# Leading boilerplate stripped so a category card reads "Best Picture", not
# "Oscar winner: Best Picture". Applied in order; a leading edition year is
# stripped first.
_CATEGORY_STRIP = [
    re.compile(r"^\d{4}\s+", re.IGNORECASE),
    re.compile(r"^oscar winner:\s*", re.IGNORECASE),
    re.compile(r"^oscar (?:nominations for|nominees:)\s*", re.IGNORECASE),
    re.compile(r"^oscar for\s*", re.IGNORECASE),
    re.compile(r"^emmy award for\s*", re.IGNORECASE),
    re.compile(r"^emmy nominations:\s*", re.IGNORECASE),
    re.compile(r"^grammy winner:\s*", re.IGNORECASE),
    re.compile(r"^grammy (?:nominations for)\s*", re.IGNORECASE),
    re.compile(r"^tony award for\s*", re.IGNORECASE),
]


@dataclass(frozen=True)
class AwardsCeremonyConfig:
    """Everything that distinguishes one awards ceremony from another."""

    slug: str  # canonical URL slug, e.g. "oscars"
    display: str  # human ceremony name, e.g. "The Oscars"
    ticker: str  # Kalshi ticker stem matched (substring) in external_id, e.g. "KXOSCAR"
    marquee_re: re.Pattern  # matches the marquee category NAME (Best Picture, …)
    aliases: tuple[str, ...] = field(default_factory=tuple)  # extra slug spellings


CEREMONIES: dict[str, AwardsCeremonyConfig] = {
    "oscars": AwardsCeremonyConfig(
        slug="oscars",
        display="The Oscars",
        ticker="KXOSCAR",
        marquee_re=re.compile(r"best picture", re.IGNORECASE),
        aliases=("oscar", "academy-awards", "academy-award", "the-oscars"),
    ),
    "emmys": AwardsCeremonyConfig(
        slug="emmys",
        display="The Emmys",
        ticker="KXEMMY",  # excludes KXSPORTSEMMY (different ceremony) — not a substring
        marquee_re=re.compile(r"drama series", re.IGNORECASE),
        aliases=("emmy", "the-emmys"),
    ),
    "grammys": AwardsCeremonyConfig(
        slug="grammys",
        display="The Grammys",
        ticker="KXGRAM",
        marquee_re=re.compile(r"album of the year", re.IGNORECASE),
        aliases=("grammy", "the-grammys"),
    ),
    "tonys": AwardsCeremonyConfig(
        slug="tonys",
        display="The Tony Awards",
        ticker="KXTONYAWARDS",
        marquee_re=re.compile(r"best musical", re.IGNORECASE),
        aliases=("tony", "tony-awards", "the-tonys"),
    ),
}

# slug (canonical + alias) -> config, built once.
_BY_SLUG: dict[str, AwardsCeremonyConfig] = {}
for _cfg in CEREMONIES.values():
    _BY_SLUG[_cfg.slug] = _cfg
    for _a in _cfg.aliases:
        _BY_SLUG[_a] = _cfg


# ---------------------------------------------------------------------------
# Pure helpers — unit-tested.
# ---------------------------------------------------------------------------


def parse_awards_slug(slug: str) -> tuple[AwardsCeremonyConfig | None, int | None]:
    """Parse an awards slug into (ceremony_config, edition_year_2digit | None).

    "oscars" -> (oscars, None); "oscars-2027" -> (oscars, 27);
    "oscars-27" -> (oscars, 27); "academy-awards-2027" -> (oscars, 27)."""
    s = (slug or "").strip().lower()
    if not s:
        return None, None
    year: int | None = None
    m = re.search(r"-(20\d\d|\d{2})$", s)
    if m:
        raw = m.group(1)
        year = int(raw) % 100
        s = s[: m.start()]
    cfg = _BY_SLUG.get(s)
    return cfg, year


def edition_year(external_id: str | None, resolution_date=None) -> int | None:
    """The 2-digit ceremony edition year for a market.

    The Kalshi ticker carries it as the first ``-NN`` group
    (``KXOSCARPIC-27`` -> 27; ``KXEMMYDSERIES-26SEP14`` -> 26;
    ``KXEMMYNOMS-26-DS`` -> 26). A 2-digit token is only accepted as an edition
    year when it's PLAUSIBLE (2020s–2040s) — Grammy tickers end in a Kalshi series
    id (``KXGRAMAOTY-69``), not a year, so an implausible token falls through to
    the resolution date's year (2027) instead of yielding "The Grammys 2069"."""
    m = re.search(r"-(\d{2})(?!\d)", external_id or "")
    if m:
        yr = int(m.group(1))
        if 20 <= yr <= 45:  # a real ceremony edition year, not a series id
            return yr
    if resolution_date is not None:
        try:
            return resolution_date.year % 100
        except (AttributeError, TypeError):
            return None
    return None


def ceremony_end_date(resolution_date) -> str | None:
    """The ceremony date to publish for an awards concept, or None when the only
    date we hold is the exchange's year-end backstop.

    A market's resolution date is a deadline, not a schedule, and for awards it is
    usually the former: measured on production 2026-09-01, the marquee markets for
    the Oscars 2027, the Grammys 2027 and the Tonys 2026 all carry the SAME instant
    (12-31T15:00:00Z), while the Emmys — a ceremony with a genuinely published date
    — carry 09-14T14:00:00Z. Three unrelated ceremonies sharing one instant is a
    default, not a date, so December 31 is never published as a ceremony date.

    Publishing it is not a harmless approximation: the awards header renders this
    field verbatim as the event's date, so the backstop reached readers as a flat
    "Dec 31" on three of the four award pages. Returning None renders nothing,
    which is what we actually know.

    A deadline also cannot establish completion in `build_event`: the result of
    one category, or the exchange's resolve-by instant, says nothing authoritative
    about whether every award in the ceremony has been announced."""
    if resolution_date is None:
        return None
    try:
        if (resolution_date.month, resolution_date.day) == _PLACEHOLDER_RESOLUTION_DAY:
            return None
        return resolution_date.isoformat()
    except (AttributeError, TypeError):
        return None


def ceremony_still_ahead(market, now: datetime | None = None) -> str | None:
    """"The Oscars 2027", when our calendar puts this award market's ceremony after today.

    #11334: a ceremony nobody has held has no results, whatever a market's status
    says. The date is the calendar's own (`majors_calendar.yaml`), never the market's:
    the exchange's year-end backstop is not a schedule. No entry, no claim.
    """
    ticker = (getattr(market, "external_id", None) or "").upper()
    cfg = next((c for c in CEREMONIES.values() if c.ticker in ticker), None)
    year = edition_year(ticker, getattr(market, "resolution_date", None)) if cfg else None
    if year is None:
        return None
    from app.utils.majors_calendar import calendar_entry_by_concept_key

    entry = calendar_entry_by_concept_key().get(f"event:awards:{cfg.slug}-20{year:02d}")
    held_on = (entry or {}).get("start")
    if held_on is None or held_on <= (now or datetime.now(timezone.utc)).date():
        return None
    return f"{cfg.display} 20{year:02d}"


def classify_market(external_id: str | None, name: str | None) -> str:
    """Classify an award market: "category" (a co-equal winner category),
    "nominations" (who gets nominated), or "novelty" (attendance/most-wins/etc.).

    Nominations win first (ticker "NOM" or name says nomination/nominee, or asks
    whether someone gets nominated); then a real award category by name; anything
    else is a novelty prop."""
    eid = (external_id or "").upper()
    n = (name or "").lower()
    if ("NOM" in eid or "nomination" in n or "nominee" in n
            or _NOMINATED_RE.search(_RELATIVE_NOMINATED_RE.sub(" ", n))):
        return "nominations"
    if _CATEGORY_NAME_RE.search(name or ""):
        return "category"
    return "novelty"


def clean_category_label(name: str | None) -> str:
    """Strip ceremony boilerplate so a card reads the bare category.

    "Oscar winner: Best Picture" -> "Best Picture";
    "Emmy Award for Drama Series" -> "Drama Series";
    "2026 Oscar for Best Music (Original Score)?" -> "Best Music (Original Score)"."""
    s = (name or "").strip()
    if not s:
        return name or ""
    s = s.rstrip("?").strip()
    for pat in _CATEGORY_STRIP:
        new = pat.sub("", s).strip()
        if new != s:
            s = new
    return s or (name or "")


def derive_awards_concept(
    external_id: str | None, name: str | None = None
) -> dict | None:
    """Map an awards MARKET to its ceremony event concept, or None if not an award.

    L2-88 discovery-entry helper (the co-equal analogue of `derive_ufc_concept`):
    search/typeahead and the futures-detail breadcrumb call this to surface a matched
    Oscar/Emmy/Tony/Grammy category market as a first-class ``event:awards:<ceremony>``
    row / "Part of:" link. Matches the unambiguous Kalshi ticker stem in external_id
    (``KXOSCARPIC-27`` → oscars); falls back to a ceremony keyword in the market name
    (``"Oscar winner: Best Picture"`` → oscars) when the ticker is absent. Returns the
    BARE ceremony slug (no edition), which the adapter resolves to the latest rich
    edition — so the link is never dead even for an older-edition market."""
    eid = (external_id or "").upper()
    for cfg in CEREMONIES.values():
        if cfg.ticker.upper() in eid:
            return {"key": f"event:awards:{cfg.slug}", "name": cfg.display, "domain": "awards"}
    # Name fallback: category/novelty markets carry the ceremony word ("Oscar",
    # "Emmy Award", "Grammy", "Tony Award"). Keyed off the display stem, longest
    # first so "Tony Award" wins before a bare "tony" substring elsewhere.
    n = (name or "").lower()
    _NAME_STEMS = (
        ("academy award", "oscars"),
        ("oscar", "oscars"),
        ("emmy", "emmys"),
        ("grammy", "grammys"),
        ("tony award", "tonys"),
    )
    for stem, slug in _NAME_STEMS:
        if stem in n:
            cfg = CEREMONIES.get(slug)
            if cfg is not None:
                return {"key": f"event:awards:{cfg.slug}", "name": cfg.display, "domain": "awards"}
    return None


class AwardsEventAdapter:
    """Event-concept adapter for awards ceremonies (co_equal_list). Resolves
    ``event:awards:<ceremony>[-<year>]`` into the generic envelope, grouping the
    ceremony's category markets by edition and rendering them as co-equal children
    plus a nominations/props section."""

    domain = "awards"

    async def build_event(self, slug: str, db: AsyncSession) -> dict | None:
        from app.models import FuturesMarket
        from app.utils.futures_price_screen import (
            _board_has_a_verdict,
            _fleet_newest_observation,
            dated_trade_points,
            project_dated_trade_market,
            withheld_price_outcome_ids_for_markets,
        )
        from app.utils.market_staleness import (
            board_touched_at,
            stale_observation_keys,
            unobserved_board_keys,
        )
        from app.utils.outcome_display import (
            is_field_outcome,
            is_placeholder_outcome_name,
            normalize_display_probs,
        )

        cfg, want_year = parse_awards_slug(slug)
        if cfg is None:
            return None

        # All of this ceremony's markets. The KX ticker stem is unambiguous, so
        # match on it directly (no llm_sport_category filter needed) — this also
        # catches any mis-categorized ones.
        #
        # #7979: settled editions are INCLUDED. An `status == "open"` filter here
        # deleted the page at the exact moment the ceremony became a result: the
        # 2026 Emmys are 55 markets, every one of them `resolved` and none `open`,
        # so the query returned nothing, `build_event` returned None, and the route
        # 404'd into a reader-facing "Event not found" (HTTP 200, so no health
        # counter saw it). Same predicate as `SoccerEventAdapter`, whose settled
        # World Cup 2026 concept serves today. The edition gate below (`_in_edition`
        # on the 2-digit year) is what keeps a prior edition out, not the status.
        q = (
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(
                FuturesMarket.status.in_(["open", "resolved", "closed", "settled"]),
                FuturesMarket.external_id.ilike(f"%{cfg.ticker}%"),
            )
        )
        markets = list((await db.execute(q)).scalars().unique().all())
        if not markets:
            return None

        def _real_outcomes(m):
            return [
                o
                for o in (m.outcomes or [])
                if o.name
                and not is_field_outcome(o.name)
                and not is_placeholder_outcome_name(o.name)
            ]

        def _real_count(m) -> int:
            return len(_real_outcomes(m))

        # Classify + tag each market with its edition year.
        tagged = []
        for m in markets:
            # Defensive: a foreign ticker that happens to contain the stem but
            # isn't this ceremony (none known today) still classifies harmlessly.
            kind = classify_market(m.external_id, m.name)
            yr = edition_year(m.external_id, getattr(m, "resolution_date", None))
            tagged.append((m, kind, yr))

        winner_cats_all = [t for t in tagged if t[1] == "category" and _real_count(t[0]) >= 2]
        if not winner_cats_all:
            return None

        # Pick the edition. If the slug named a year, use it. Otherwise prefer the
        # LATEST edition that has a real field (>=3 winner categories); if none does,
        # fall back to the latest edition present (honest gap for thin ceremonies).
        years_present = sorted(
            {t[2] for t in winner_cats_all if t[2] is not None}, reverse=True
        )
        chosen_year: int | None
        if want_year is not None:
            chosen_year = want_year
        else:
            rich = [
                y
                for y in years_present
                if sum(1 for t in winner_cats_all if t[2] == y) >= 3
            ]
            chosen_year = (rich or years_present or [None])[0]

        def _in_edition(t) -> bool:
            # When no edition year could be parsed for a ceremony (e.g. Grammys via
            # a null resolution date), don't filter it out.
            return chosen_year is None or t[2] == chosen_year or t[2] is None

        winner_cats = [t[0] for t in winner_cats_all if _in_edition(t)]
        if not winner_cats:
            return None

        nominations = [t[0] for t in tagged if t[1] == "nominations" and _in_edition(t)]
        novelties = [t[0] for t in tagged if t[1] == "novelty" and _in_edition(t)]

        # Screen the chosen edition before selecting its hero or ranking a row.
        # An unpriced edition must never pull a previous edition into view.
        edition_markets = winner_cats + nominations + novelties
        settled_by_id = {m.id: market_assigned_settled(m) for m in edition_markets}
        open_markets = [m for m in edition_markets if not settled_by_id[m.id]]
        priced_by_market = {}
        trade_backed_markets = set()
        if open_markets:
            withheld_by_market = await withheld_price_outcome_ids_for_markets(
                db, open_markets
            )
            fleet_stamp = await _fleet_newest_observation(db, *open_markets)
            for m in open_markets:
                withheld = withheld_by_market.get(m.id)
                if withheld is None:
                    continue
                trades = dated_trade_points(withheld)
                if trades:
                    trade_backed_markets.add(m.id)
                observations = [(o.id, o.last_updated) for o in m.outcomes if o.id not in trades]
                withheld |= stale_observation_keys(observations)
                withheld |= unobserved_board_keys(
                    observations,
                    board_touched_at=board_touched_at(m),
                    fleet_newest_observation=fleet_stamp,
                    board_has_a_verdict=_board_has_a_verdict(m.outcomes),
                )
                priced_by_market[m.id] = [
                    o
                    for o in _real_outcomes(project_dated_trade_market(m, withheld))
                    if o.id not in withheld and o.current_probability is not None
                ]

        def _has_answer(m) -> bool:
            return settled_by_id[m.id] or bool(priced_by_market.get(m.id))

        winner_cats = [m for m in winner_cats if _has_answer(m)]
        if not winner_cats:
            return None
        nominations = [m for m in nominations if _has_answer(m)]
        novelties = [m for m in novelties if _has_answer(m)]

        # Marquee = the ceremony's headline category (Best Picture, …); else the
        # richest field. It becomes the head-to-head hero AND stays in the category
        # rail (parity with a card's main event).
        marquee = next(
            (m for m in winner_cats if cfg.marquee_re.search(m.name or "")), None
        )
        if marquee is None:
            marquee = max(winner_cats, key=_real_count)

        def _outcomes(m, limit=8):
            real = _real_outcomes(m) if settled_by_id[m.id] else priced_by_market[m.id]
            displayed = sorted(
                real, key=lambda o: float(o.current_probability or 0), reverse=True
            )[:limit]
            # #5349: price-ranked previews can omit the actual winner. Keep every
            # named authoritative grade from the FULL category, even when its
            # price is absent or it was outside the nominee/field preview.
            displayed.extend(
                o
                for o in (m.outcomes or [])
                if o.name
                and bool(getattr(o, "is_winner", False))
                and not any(o.id == shown.id for shown in displayed)
            )
            return displayed

        # Marquee competitors (the hero head-to-head + settled crown).
        # #5809: bound to a name so the price-age fold below runs over the SAME
        # rows the card displays: `_outcomes` limits the ungraded nominee preview
        # to40 and preserves authoritative winners outside that preview. The full
        # `marquee.outcomes` can still rank ungraded rows no reader sees.
        marquee_outcomes = _outcomes(marquee, limit=40)
        competitors = []
        for o in marquee_outcomes:
            competitors.append(
                {
                    "name": o.name,
                    "probability": (
                        round(float(o.current_probability), 4)
                        if not settled_by_id[marquee.id]
                        else None
                    ),
                    "won": bool(getattr(o, "is_winner", False)),
                }
            )

        # #5349: this adapter holds category markets, not a complete authoritative
        # ceremony roster/calendar. Even every currently known category being
        # graded cannot prove the whole ceremony finished. The existing unknown
        # envelope phase makes no upcoming/live/completed claim at the reader.
        event_status = "unknown"
        marquee_res = getattr(marquee, "resolution_date", None)

        normalize_display_probs(
            competitors, field_complete=(
                marquee.id not in trade_backed_markets
                and len(competitors) == _real_count(marquee)
            )
        )
        competitors.sort(key=lambda c: (c["probability"] or -1), reverse=True)

        def _child(m, *, kind=None, prop_type=None):
            outs = _outcomes(m)
            # #5349: own assigned state dominates; another category's grade and
            # this category's price cannot announce its result. Read all outcomes,
            # not the preview, so an actual winner beyond the slice still settles.
            settled = settled_under_assigned_state(
                inferred=False,
                assigned_settled=market_assigned_settled(m),
            )
            winners = [
                o.name
                for o in (m.outcomes or [])
                if o.name and bool(getattr(o, "is_winner", False))
            ]
            row = {
                "market_id": m.id,
                "market_name": clean_category_label(m.name),
                "source": m.source,  # data-only (audit); not rendered
                "settled": settled,
                "graded_winner": winners[0] if len(winners) == 1 else None,
                "probability": (
                    round(float(outs[0].current_probability), 4)
                    if outs and not settled
                    else None
                ),
                "outcomes": [
                    {
                        "name": o.name,
                        "won": bool(getattr(o, "is_winner", False)),
                        "probability": (
                            round(float(o.current_probability), 4)
                            if not settled
                            else None
                        ),
                    }
                    for o in outs
                ],
            }
            if kind:
                row["kind"] = kind
            if prop_type:
                row["prop_type"] = prop_type
            return row

        # Children: every winner category (co-equal list) + nominations + novelties
        # as props. Categories sort by leader probability (most-decided first reads
        # like a real ballot); marquee floats to the front.
        cat_children = [_child(m) for m in winner_cats]
        cat_children.sort(
            key=lambda c: (c["market_id"] != marquee.id, -(c["probability"] or 0))
        )
        nom_children = [_child(m, kind="prop", prop_type="nominations") for m in nominations]
        nov_children = [
            _child(m, kind="prop", prop_type="occurrence") for m in novelties
        ]
        children = cat_children + nom_children + nov_children

        sections = [
            {
                "type": "categories",
                "label": "Categories",
                "market_ids": [c["market_id"] for c in cat_children],
            }
        ]
        prop_ids = [c["market_id"] for c in nom_children + nov_children]
        if prop_ids:
            sections.append(
                {
                    "type": "props",
                    "label": "Nominations & props",
                    "market_ids": prop_ids,
                }
            )

        year_suffix = f"-20{chosen_year:02d}" if chosen_year is not None else ""
        return {
            "event": {
                "key": f"event:awards:{cfg.slug}{year_suffix}",
                "domain": "awards",
                "name": (
                    f"{cfg.display} 20{chosen_year:02d}"
                    if chosen_year is not None
                    else cfg.display
                ),
                "status": event_status,
                "start_date": None,
                "end_date": ceremony_end_date(marquee_res),
                "venue": None,
                "location": None,
                "is_major": True,  # award ceremonies are marquee cultural events
            },
            "primary": {
                "kind": "co_equal_list",
                "label": clean_category_label(marquee.name),
                "competitors": competitors,
                "evolution_market_id": marquee.id,
                # #5778 — see `event_cycling`. #5809: over the DISPLAYED rows
                # (`marquee_outcomes`), never the market, and with this card's
                # own leg count — an awards `co_equal_list` is a bout only when
                # the category came down to two nominees.
                "price_observed_at": (
                    concept_price_observed_at_iso(
                        marquee_outcomes, "co_equal_list", len(competitors)
                    )
                    if not settled_by_id[marquee.id]
                    else None
                ),
            },
            "sections": sections,
            "children": children,
            "movers": [],
        }


# ---------------------------------------------------------------------------
# Award + edition listing identity and cross-venue field blending (#15301)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AwardsEditionListingSpec:
    """Explicit award + edition + provider-id spec (Ruling 048: never name/year)."""

    ceremony: str
    edition: int
    award_key: str
    role: str
    label: str
    providers: tuple[tuple[str, str], ...]


AWARDS_EDITION_LISTINGS: tuple[AwardsEditionListingSpec, ...] = (
    AwardsEditionListingSpec(
        ceremony="nba-cup", edition=2026, award_key="cup-mvp", role="mvp",
        label="Cup MVP", providers=(("polymarket", "1308956"),),
    ),
    AwardsEditionListingSpec(
        ceremony="nba-cup", edition=2026, award_key="cup-team", role="team",
        label="All-Tournament Team", providers=(("kalshi", "KXNBACUP1STTEAM-26"),),
    ),
    AwardsEditionListingSpec(
        ceremony="heisman", edition=2026, award_key="winner", role="lead",
        label="Heisman finalists", providers=(("kalshi", "KXHEISMAN-27"),),
    ),
    AwardsEditionListingSpec(
        ceremony="heisman", edition=2026, award_key="conference", role="conference",
        label="Winner’s conference", providers=(("polymarket", "801462"),),
    ),
    AwardsEditionListingSpec(
        ceremony="heisman", edition=2026, award_key="class", role="class",
        label="Winner’s year in school", providers=(("kalshi", "KXHEISMANSPECIAL-26CLASS"), ("polymarket", "796722")),
    ),
    AwardsEditionListingSpec(
        ceremony="heisman", edition=2026, award_key="unanimous", role="vote",
        label="Every first-place vote", providers=(("kalshi", "KXHEISMANSPECIAL-26UNANIMOUS"),),
    ),
    AwardsEditionListingSpec(
        ceremony="game-awards",
        edition=2026,
        award_key="game-of-the-year",
        role="lead",
        label="Game of the Year",
        providers=(("kalshi", "KXGAMEAWARDS-2026"), ("polymarket", "797729")),
    ),
    AwardsEditionListingSpec(
        ceremony="game-awards",
        edition=2026,
        award_key="best-game-direction",
        role="category",
        label="Best Game Direction",
        providers=(("polymarket", "800697"), ("kalshi", "KXGAMEAWARDSBGD-2026")),
    ),
    AwardsEditionListingSpec(
        ceremony="game-awards",
        edition=2026,
        award_key="best-narrative",
        role="category",
        label="Best Narrative",
        providers=(("polymarket", "800698"), ("kalshi", "KXGAMEAWARDS-BNAR")),
    ),
    AwardsEditionListingSpec(
        ceremony="game-awards",
        edition=2026,
        award_key="best-audio-design",
        role="category",
        label="Best Audio Design",
        providers=(("polymarket", "800688"), ("kalshi", "KXGAMEAWARDS-BAD")),
    ),
    AwardsEditionListingSpec(
        ceremony="game-awards",
        edition=2026,
        award_key="best-multiplayer",
        role="category",
        label="Best Multiplayer",
        providers=(("polymarket", "800696"), ("kalshi", "KXGAMEAWARDS-BMUL")),
    ),
    AwardsEditionListingSpec(
        ceremony="game-awards",
        edition=2026,
        award_key="best-mobile-game",
        role="category",
        label="Best Mobile Game",
        providers=(("polymarket", "800699"), ("kalshi", "KXGAMEAWARDS-BMOB")),
    ),
    AwardsEditionListingSpec(
        ceremony="game-awards",
        edition=2026,
        award_key="best-independent-game",
        role="category",
        label="Best Independent Game",
        providers=(("polymarket", "800700"), ("kalshi", "KXGAMEAWARDS-BIG")),
    ),
)


def _normalize_award_provider_key(source: str, raw_event_id: Any) -> tuple[str, str] | None:
    src = (source or "").strip().lower()
    raw = str(raw_event_id or "").strip()
    if not src or not raw:
        return None
    if src == "kalshi":
        return src, raw.upper()
    if src == "polymarket":
        return src, raw
    return None


_AWARDS_EDITION_BY_PROVIDER_KEY: dict[tuple[str, str], AwardsEditionListingSpec] = {}
for _award_spec in AWARDS_EDITION_LISTINGS:
    for _prov_src, _prov_eid in _award_spec.providers:
        _norm = _normalize_award_provider_key(_prov_src, _prov_eid)
        if _norm is not None:
            _AWARDS_EDITION_BY_PROVIDER_KEY[_norm] = _award_spec


def _market_field(market: Any, key: str) -> Any:
    if isinstance(market, Mapping):
        return market.get(key)
    return getattr(market, key, None)


def awards_listing_provider_key(market: Any) -> tuple[str, str] | None:
    """Extract ``(source, provider_event_id)`` from provider identifiers only.

    Never reads ``name``, ``title``, ``description``, or ``resolution_date`` so
    id-less listings cannot join via a year or ceremony name (Ruling 048).
    """
    source = str(_market_field(market, "source") or "").strip().lower()
    if source not in {"kalshi", "polymarket"}:
        return None
    md = _market_field(market, "market_metadata")
    md_map = md if isinstance(md, Mapping) else {}
    ext_id = str(_market_field(market, "external_id") or "").strip()
    group_id = str(_market_field(market, "group_id") or "").strip()

    raw_eid = ""
    if source == "kalshi":
        raw_eid = str(md_map.get("kalshi_event_ticker") or "").strip() or ext_id
        if not raw_eid and group_id.lower().startswith("kalshi:"):
            raw_eid = group_id.split(":", 1)[1].strip()
    else:
        raw_eid = str(md_map.get("polymarket_event_id") or "").strip() or ext_id
        if not raw_eid and group_id.lower().startswith("polymarket:"):
            raw_eid = group_id.split(":", 1)[1].strip()

    return _normalize_award_provider_key(source, raw_eid)


def resolve_awards_edition_listing(
    market: Any,
    *,
    ceremony: str | None = None,
    edition: int | None = None,
    role: str | None = None,
) -> AwardsEditionListingSpec | None:
    """Resolve a market's award + edition spec strictly via its provider key."""
    pkey = awards_listing_provider_key(market)
    if pkey is None:
        return None
    spec = _AWARDS_EDITION_BY_PROVIDER_KEY.get(pkey)
    if spec is None:
        return None
    if ceremony is not None and spec.ceremony != ceremony.strip().lower():
        return None
    if edition is not None and spec.edition != int(edition):
        return None
    if role is not None and spec.role != role.strip().lower():
        return None
    return spec


def awards_edition_provider_keys(
    ceremony: str,
    edition: int,
    *,
    role: str | None = None,
) -> tuple[tuple[str, str], ...]:
    """Return registered ``(source, provider_event_id)`` keys for one edition."""
    cer_clean = ceremony.strip().lower()
    ed_val = int(edition)
    role_clean = role.strip().lower() if role is not None else None
    keys: list[tuple[str, str]] = []
    for spec in AWARDS_EDITION_LISTINGS:
        if spec.ceremony != cer_clean or spec.edition != ed_val:
            continue
        if role_clean is not None and spec.role != role_clean:
            continue
        for src, eid in spec.providers:
            norm = _normalize_award_provider_key(src, eid)
            if norm is not None and norm not in keys:
                keys.append(norm)
    return tuple(keys)


def _valid_award_outcome_prob(outcome: Mapping[str, Any]) -> float | None:
    if outcome.get("price_withheld") or outcome.get("withheld_reason"):
        return None
    raw = outcome.get("probability")
    if raw is None:
        raw = outcome.get("current_probability")
    if isinstance(raw, bool) or not isinstance(raw, (int, float, Decimal)):
        return None
    p = float(raw)
    if not math.isfinite(p) or p <= 0.0 or p >= 1.0:
        return None
    return p


def _fold_award_outcome_key(text: str | None) -> str:
    """Fold outcome labels across venues without importing ``paired_metric_register``."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = ascii_only.lower().replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9\s]", " ", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def _priced_award_outcomes(
    market: Mapping[str, Any],
) -> list[tuple[str, str, Mapping[str, Any], float]]:
    from app.utils.outcome_display import is_field_outcome, is_placeholder_outcome_name

    if "top_outcomes" in market and isinstance(market["top_outcomes"], (list, tuple)):
        raw_outs = market["top_outcomes"]
    else:
        raw_outs = market.get("outcomes") or ()
    seen: set[str] = set()
    rows: list[tuple[str, str, Mapping[str, Any], float]] = []
    for o in raw_outs:
        if not isinstance(o, Mapping):
            continue
        name = str(o.get("name") or o.get("outcome_name") or "").strip()
        if not name or is_field_outcome(name) or is_placeholder_outcome_name(name):
            continue
        p = _valid_award_outcome_prob(o)
        if p is None:
            continue
        fk = _fold_award_outcome_key(name)
        if not fk or fk in seen:
            continue
        seen.add(fk)
        rows.append((fk, name, o, p))
    return rows


def _award_market_volume(market: Mapping[str, Any]) -> float:
    for key in ("volume", "volume_24h"):
        raw = market.get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(float(raw)):
            return float(raw)
    return 0.0


def _parse_award_dt(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def blend_awards_edition_markets(
    markets: Sequence[Mapping[str, Any]],
    spec: AwardsEditionListingSpec,
    *,
    preferred_ids: Collection[int] = (),
) -> dict[str, Any] | None:
    """Blend cross-venue listings for one award category into one field per nominee."""
    if not markets:
        return None

    from app.utils.futures_source_mark import verified_futures_source_mark
    from app.utils.futures_source_merge import blend_with_verdict

    # Keep at most one listing per venue (most priced outcomes, preferred id, volume, lower id).
    by_venue: dict[str, tuple[Mapping[str, Any], list[tuple[str, str, Mapping[str, Any], float]]]] = {}
    all_ids: list[int] = []
    for m in markets:
        mid = m.get("id")
        if isinstance(mid, int) and not isinstance(mid, bool) and mid not in all_ids:
            all_ids.append(mid)
        src = str(m.get("source") or "").strip().lower()
        if not src:
            continue
        priced = _priced_award_outcomes(m)
        cand_rank = (
            len(priced),
            1 if (isinstance(mid, int) and mid in preferred_ids) else 0,
            _award_market_volume(m),
            -(int(mid) if isinstance(mid, int) else 0),
        )
        prev = by_venue.get(src)
        if prev is None:
            by_venue[src] = (m, priced)
        else:
            prev_m, prev_priced = prev
            prev_mid = prev_m.get("id")
            prev_rank = (
                len(prev_priced),
                1 if (isinstance(prev_mid, int) and prev_mid in preferred_ids) else 0,
                _award_market_volume(prev_m),
                -(int(prev_mid) if isinstance(prev_mid, int) else 0),
            )
            if cand_rank > prev_rank:
                by_venue[src] = (m, priced)

    priced_venues = [(m, priced) for m, priced in by_venue.values() if priced]
    if not priced_venues:
        return None

    priced_venues.sort(
        key=lambda item: (
            1 if item[0].get("id") in preferred_ids else 0,
            len(item[1]),
            _award_market_volume(item[0]),
            -(int(item[0]["id"]) if isinstance(item[0].get("id"), int) else 0),
        ),
        reverse=True,
    )
    primary, primary_priced = priced_venues[0]
    primary_id = primary.get("id")

    twin_ids: list[int] = []
    for existing_tid in primary.get("_twin_market_ids") or ():
        if (
            isinstance(existing_tid, int)
            and not isinstance(existing_tid, bool)
            and existing_tid != primary_id
            and existing_tid not in twin_ids
        ):
            twin_ids.append(existing_tid)
    for mid in all_ids:
        if mid != primary_id and mid not in twin_ids:
            twin_ids.append(mid)

    if len(priced_venues) == 1:
        single_out = dict(primary)
        if twin_ids:
            single_out["_twin_market_ids"] = twin_ids
        single_out["_awards_spec_label"] = spec.label
        return single_out

    # Multiple venues with live prices: blend each nominee via blend_with_verdict.
    venue_maps: list[tuple[str, dict[str, tuple[str, Mapping[str, Any], float]]]] = []
    ordered_keys: list[str] = []
    contributing_sources: list[str] = []
    for m, priced in priced_venues:
        src = str(m.get("source") or "").strip().lower()
        if src and src not in contributing_sources:
            contributing_sources.append(src)
        kmap: dict[str, tuple[str, Mapping[str, Any], float]] = {}
        for fk, name, o_row, prob in priced:
            kmap[fk] = (name, o_row, prob)
            if fk not in ordered_keys:
                ordered_keys.append(fk)
        venue_maps.append((src, kmap))

    blended_outcomes: list[dict[str, Any]] = []
    newest_dt: datetime | None = None
    for m, _ in priced_venues:
        m_dt = _parse_award_dt(m.get("newest_outcome_updated_at"))
        if m_dt is not None and (newest_dt is None or m_dt > newest_dt):
            newest_dt = m_dt

    for fk in ordered_keys:
        venue_rows: list[dict[str, Any]] = []
        matched_outcomes: list[tuple[str, str, Mapping[str, Any]]] = []
        for src, kmap in venue_maps:
            hit = kmap.get(fk)
            if hit is None:
                continue
            oname, o_row, prob = hit
            venue_rows.append({"source": src, "probability": prob})
            matched_outcomes.append((src, oname, o_row))
        if not venue_rows:
            continue
        used_rows: list[dict[str, Any]] = []
        blended_p, _div, rule_name = blend_with_verdict(venue_rows, source_rows=used_rows)
        if blended_p is None:
            continue
        primary_hit = next(
            (item for item in matched_outcomes if item[0] == str(primary.get("source") or "").strip().lower()),
            matched_outcomes[0],
        )
        rep_name = primary_hit[1]
        rep_row = primary_hit[2]
        rep_id = rep_row.get("id") or matched_outcomes[0][2].get("id")
        rep_img = next((r.get("image_url") for _, _, r in matched_outcomes if r.get("image_url")), None)
        rep_open = next(
            (r.get("opening_probability") for _, _, r in matched_outcomes if r.get("opening_probability") is not None),
            None,
        )
        latest_o_dt: datetime | None = None
        for _, _, r in matched_outcomes:
            odt = _parse_award_dt(r.get("last_updated") or r.get("observed_at"))
            if odt is not None and (latest_o_dt is None or odt > latest_o_dt):
                latest_o_dt = odt
        if latest_o_dt is not None and (newest_dt is None or latest_o_dt > newest_dt):
            newest_dt = latest_o_dt

        src_mark = verified_futures_source_mark(
            ((r["source"], r["probability"]) for r in used_rows),
            blended_p,
            rule_name or "",
        )
        out_entry: dict[str, Any] = {
            **({} if not isinstance(rep_row, Mapping) else {
                k: v for k, v in rep_row.items()
                if k not in {"rendered_percent", "unfloored_percent", "kalshi_no_bid", "probability", "source_mark"}
            }),
            "name": rep_name,
            "probability": float(blended_p),
            "source_mark": src_mark,
        }
        if rep_id is not None:
            out_entry["id"] = rep_id
        if rep_img is not None:
            out_entry["image_url"] = rep_img
        if rep_open is not None:
            out_entry["opening_probability"] = rep_open
        if latest_o_dt is not None:
            out_entry["last_updated"] = latest_o_dt.isoformat()
        blended_outcomes.append(out_entry)

    if not blended_outcomes:
        return None

    blended_outcomes.sort(
        key=lambda o: (-float(o["probability"]), _fold_award_outcome_key(str(o.get("name") or "")))
    )

    vols = [
        float(m["volume"])
        for m, _ in priced_venues
        if isinstance(m.get("volume"), (int, float))
        and not isinstance(m.get("volume"), bool)
        and math.isfinite(float(m["volume"]))
    ]
    blended_market = dict(primary)
    blended_market.pop("member_page_numbers", None)
    blended_market["source"] = "blend"
    blended_market["blended_sources"] = sorted(contributing_sources)
    blended_market["top_outcomes"] = blended_outcomes
    blended_market["outcomes"] = blended_outcomes
    if twin_ids:
        blended_market["_twin_market_ids"] = twin_ids
    blended_market["_awards_spec_label"] = spec.label
    if newest_dt is not None:
        blended_market["newest_outcome_updated_at"] = newest_dt.isoformat()
    if vols:
        blended_market["volume"] = sum(vols)
    return blended_market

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

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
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

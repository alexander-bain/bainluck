"""Dynamic ``long_shot_movers`` grouped-card producer (#12288 Wave 1, Idea #15).

PILLAR: DISCOVER · TRUTH
SHIP: Guarded 24-hour waking-long-shot container selecting open markets that sat
at ``<= 12%`` 24 hours ago, now trade at ``>= 8%``, and climbed at least
``+6 points`` (``>= +0.06``), with freshness and liquidity guards so un-traded
quotes never trigger a false move, cross-source twin blending via
``futures_source_merge.blend_with_verdict``, and one row per thing after
ranking so the strongest mover in a multi-market family always wins. Every shift
is formatted in points (never ``%``), with a dynamic ``context_line`` explaining
the exact filter.

"24 hours ago" is a stored reading of that time, and both numbers are the ones that the
market's own page printed. A market that two venues list has two pages, and its row prints the
blend of them. ``app.utils.biggest_movers`` and ``app.utils.movement_readings`` hold those rules
for this card and for the biggest movers.

Publication gate: candidate definition lives in ``backend/data/discover/candidates/``
and is NOT registered in ``ROUNDUP_PRODUCERS`` until licensed via the Discover
exam and ``/grade/groupings``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from app.utils.candidate_editorial_copy import plain_market_subject
from app.utils.container_presentation import market_destination
from app.utils.futures_source_merge import blend_with_verdict
from app.utils.lopsided_group_guard import (
    ALL_CALL_217_TRAITS,
    TraitHit,
    repair_lopsided_group,
)
from app.utils.movement_readings import (
    Listed,
    can_be_followed,
    has_a_wide_book,
    league_name,
    leave_room,
    load_markets,
    movement_member,
    pages_now,
    same_words,
    shown_chance,
    stored_prices,
    traded_markets,
    utc,
    whose_chance,
)
from app.utils.roundup_containers import (
    RoundupMembers,
    RoundupProducer,
    RoundupRefusal,
    compose_roundup_container,
    compose_roundup_feed_item,
    validate_roundup_definition,
)
from app.utils.roundup_page_percent import (
    as_on_their_pages,
    move_on_its_page,
    percent_text,
    whole_percent,
)
from app.utils.tonights_games import _parse_dt

__all__ = [
    "CANDIDATE_LONG_SHOT_MOVERS_PATH",
    "CANDIDATE_LONG_SHOT_MOVERS_ROWS_PATH",
    "PRODUCER_KIND_LONG_SHOT_MOVERS",
    "LongShotMover",
    "build_long_shot_movers_grading_candidate",
    "build_long_shot_movers_producer",
    "compose_long_shot_movers_card_and_container",
    "load_candidate_definition",
    "load_candidate_eval_rows",
    "produce_long_shot_movers",
    "select_long_shot_movers",
]

PRODUCER_KIND_LONG_SHOT_MOVERS = "long_shot_movers"

CANDIDATE_LONG_SHOT_MOVERS_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "discover"
    / "candidates"
    / "roundup-long-shot-movers.json"
)

CANDIDATE_LONG_SHOT_MOVERS_ROWS_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "discover"
    / "candidates"
    / "roundup-long-shot-movers-rows.json"
)

#: Banned in the words that this module writes. ``whose_chance`` holds the list for a market's
#: own title, where "the bridge is opened by June" is plain English.
_FORBIDDEN_COPY_RE = re.compile(
    r"\b(?:questions?|stale|venues?|kalshi|polymarket|opened)\b",
    re.IGNORECASE,
)
_DAY = timedelta(hours=24)
#: How many markets are looked at. The card has four rows.
_SHORTLIST_LIMIT = 80
#: The prices of a field can add up to this much, and its page prints 12% for a price of 19%.
_FULLEST_FIELD = 1.6
#: Two venues close the same market up to this many days apart (``hub_cross_venue_fold``).
_ONE_DEADLINE = timedelta(days=3)
#: The titles whose short form says everything: "Harbor Seals · NBA Northwest".
_DIVISION_RACE = re.compile(
    r"(?:NBA|NFL|NHL|MLB) .+ Division (?:Winner|Champion)$", re.IGNORECASE
)
#: A venue's name for the Super Bowl. In small letters it is what people hunt.
_SUPER_BOWL = re.compile(r"\b(?:\d{4}\s+)?Big\s+Game\b(?!\s+[Hh]unt)")


@dataclass(frozen=True)
class LongShotMover:
    market_id: int
    subject: Optional[str]
    outcome_name: str
    prior_prob: float
    current_prob: float
    prior_pct: int
    current_pct: int
    #: How far its venues' own readings climbed, on average.
    climbed: float
    source: str
    twin_key: str
    contributing_market_ids: tuple[int, ...]
    card: dict[str, Any]
    read_at: Optional[datetime] = None
    closes_at: Optional[datetime] = None
    #: False when its page prints a number now, and nothing certain is known about a day ago.
    is_told: bool = True

    @property
    def gain_points(self) -> int:
        return self.current_pct - self.prior_pct

    @property
    def shown(self) -> tuple[float, float]:
        """The chances behind the two percents that its page printed."""
        return shown_chance(self.prior_prob, self.prior_pct), shown_chance(
            self.current_prob, self.current_pct
        )


@dataclass(frozen=True)
class _Rule:
    max_prior_prob: float = 0.12
    min_current_prob: float = 0.08
    min_gain_points: int = 6
    max_quote_age_hours: float = 6.0
    min_volume: float = 1000.0
    min_members: int = 3
    max_card_rows: int = 4

    def holds(self, mover: LongShotMover) -> bool:
        """The limits are for what a reader sees. The readings have to have climbed as well: a
        share also grows when only the prices of its rivals fall."""
        then, now = mover.shown
        return (
            0.0 < then <= self.max_prior_prob + 1e-9
            and self.min_current_prob - 1e-9 <= now < 1.0
            and mover.climbed * 100.0 >= self.min_gain_points - 1e-9
            and mover.gain_points >= self.min_gain_points
        )

    @property
    def footer(self) -> str:
        return (
            f"At {whole_percent(self.max_prior_prob)}% or less a day ago,"
            f" and up {self.min_gain_points} points or more since."
        )


def _assert_clean_copy(text: str) -> str:
    cleaned = " ".join(str(text or "").split())
    if _FORBIDDEN_COPY_RE.search(cleaned):
        raise ValueError(f"Forbidden copy token in reader text: {cleaned!r}")
    return cleaned


def _twin_key(title: Any, answer: Any) -> str:
    return f"{same_words(answer)}::{same_words(title)}"


def _coerce_utc(now: Optional[datetime]) -> datetime:
    return utc(now) or datetime.now(timezone.utc)


def _read_at(market: Mapping[str, Any]) -> Optional[datetime]:
    """When the market's prices were last read."""
    for field in ("prices_updated_at", "last_traded_at", "updated_at"):
        if market.get(field) is not None:
            return utc(_parse_dt(market[field]))
    return None


def _passes_liquidity_guard(market: Mapping[str, Any], min_volume: float) -> bool:
    if min_volume <= 0:
        return True
    vol_raw = (
        market.get("volume")
        if market.get("volume") is not None
        else market.get("volume_24h")
    )
    if vol_raw is None:
        return False
    try:
        return float(vol_raw) >= min_volume
    except (TypeError, ValueError):
        return False


def _subject(title: str, answer: str, sport: Optional[str] = None) -> Optional[str]:
    """Whose chance it is, in the market's own words. They hold the deadline, the ceremony and
    the condition that a shorter form would lose."""
    short = (
        plain_market_subject(title, answer)
        if _DIVISION_RACE.match(title.strip())
        else None
    )
    return short or whose_chance(
        _SUPER_BOWL.sub("Super Bowl", title), answer, sport=sport
    )


def _mover(
    market: Mapping[str, Any],
    answer: str,
    readings: tuple[float, float],
    percents: tuple[int, int],
    **more: Any,
) -> LongShotMover:
    from app.utils.biggest_movers import deadline_family_key

    title = str(
        market.get("page_title") or market.get("name") or market.get("title") or ""
    ).strip()
    subject = _subject(title, answer, market.get("title_sport"))
    thing = {
        **market,
        "title": subject or title,
        "outcome_name": answer,
        "market_name": title,
    }
    return LongShotMover(
        market_id=int(market["id"]),
        subject=subject,
        outcome_name=answer,
        prior_prob=readings[0],
        current_prob=readings[1],
        prior_pct=percents[0],
        current_pct=percents[1],
        climbed=readings[1] - readings[0],
        source=str(market.get("source") or "single").strip().lower() or "single",
        twin_key=_twin_key(title, answer),
        contributing_market_ids=(int(market["id"]),),
        card={**thing, "family_key": deadline_family_key(thing)},
        closes_at=utc(market.get("resolution_date")),
        **more,
    )


def _answers_a_day_ago(outcomes: Sequence[Any]) -> list[dict[str, Any]]:
    """Every answer's reading a day ago, or nothing if one is unknown.

    Whether somebody bid on an answer a day ago is not stored here, so a list with an
    answer that nobody bids on now is not complete either.
    """
    answers = [
        {
            "id": out.get("id"),
            "name": out.get("name"),
            "probability": out.get("prior_24h_probability"),
        }
        for out in outcomes
        if isinstance(out, Mapping)
    ]
    unknown = any(a["probability"] is None for a in answers) or any(
        isinstance(out, Mapping) and out.get("current_yes_bid") == 0 for out in outcomes
    )
    return [] if unknown else answers


def _movers_with_both_numbers(
    market: Any, now: datetime, rule: _Rule
) -> Iterable[LongShotMover]:
    """The answers of a market that brings its own ``prior_24h_probability``."""
    if not isinstance(market, Mapping) or not isinstance(market.get("id"), int):
        return
    read_at = _read_at(market)
    if (
        str(market.get("status") or "").strip().lower() != "open"
        or read_at is None
        or not timedelta(seconds=-300)
        <= now - read_at
        <= timedelta(hours=rule.max_quote_age_hours)
        or not _passes_liquidity_guard(market, rule.min_volume)
    ):
        return
    outcomes = market.get("outcomes") or ()
    for out in outcomes:
        if not isinstance(out, Mapping) or not can_be_followed(out.get("name")):
            continue
        name = str(out["name"])
        try:
            prior, current = float(out["prior_24h_probability"]), float(
                out["probability"]
            )
        except (KeyError, TypeError, ValueError):
            continue
        move = move_on_its_page(
            prior,
            current,
            market,
            name.__eq__,
            answers_then=_answers_a_day_ago(outcomes),
        )
        if move is not None:
            yield _mover(
                market, " ".join(name.split()), (prior, current), move, read_at=read_at
            )


def _one_contract(twins: Sequence[LongShotMover]) -> Iterable[list[LongShotMover]]:
    """The movers of one title and answer, apart where they close on different dates."""
    found: list[list[LongShotMover]] = []
    never = datetime.max.replace(tzinfo=timezone.utc)
    for mover in sorted(twins, key=lambda mv: (mv.closes_at or never, mv.market_id)):
        last = found[-1] if found else None
        if last and (
            mover.closes_at is None
            or last[0].closes_at is None
            or mover.closes_at - last[0].closes_at <= _ONE_DEADLINE
        ):
            last.append(mover)
        else:
            found.append([mover])
    return found


def _blend_cross_source_twins(
    raw_movers: Sequence[LongShotMover],
) -> tuple[list[LongShotMover], list[tuple[Any, ...]]]:
    """One mover for each contract, whatever number of venues list it.

    The shares that the pages print are blended, not the prices behind them. A venue that did
    not move counts as much as one that did, and one that says nothing certain about a day ago
    leaves the contract without a number. Two games can share a title, and many a market of a
    game is not linked to it.
    """
    games: dict[str, set[Any]] = {}
    for mv in raw_movers:
        games.setdefault(mv.twin_key, set()).add(mv.card.get("event_id"))
    by_twin: dict[tuple[str, Any], list[LongShotMover]] = {}
    for mv in raw_movers:
        two_games = len(games[mv.twin_key] - {None}) > 1
        game = mv.card.get("event_id") if two_games else None
        by_twin.setdefault((mv.twin_key, game), []).append(mv)

    resolved: list[LongShotMover] = []
    drop_reasons: list[tuple[Any, ...]] = []
    for (twin_key, _), twins in by_twin.items():
        for copies in _one_contract(twins):
            # A venue can store one contract twice. The copy that was read last is right.
            by_source: dict[str, LongShotMover] = {}
            for mv in sorted(
                copies,
                key=lambda mv: (
                    mv.read_at is not None and mv.read_at.timestamp(),
                    mv.gain_points,
                    -mv.market_id,
                ),
            ):
                by_source[mv.source] = mv
            if not all(mv.is_told for mv in by_source.values()):
                if any(mv.is_told for mv in by_source.values()):
                    drop_reasons.append(("mover_untold_at_a_venue", twin_key))
                continue
            sources = sorted(by_source)
            primary = by_source["kalshi" if "kalshi" in by_source else sources[0]]
            if len(sources) == 1:
                resolved.append(primary)
                continue
            (then_val, then_div, then_rule), (now_val, now_div, now_rule) = (
                blend_with_verdict(
                    [
                        {"source": s, "probability": by_source[s].shown[end]}
                        for s in sources
                    ]
                )
                for end in (0, 1)
            )
            if (
                None in (now_val, then_val)
                or now_div is not None
                or then_div is not None
                or ("divergence_gate" in (now_rule, then_rule))
            ):
                drop_reasons.append(("mover_divergence_gate", twin_key))
                continue
            resolved.append(
                replace(
                    primary,
                    prior_prob=float(then_val),
                    current_prob=float(now_val),
                    prior_pct=whole_percent(float(then_val)),
                    current_pct=whole_percent(float(now_val)),
                    climbed=sum(mv.climbed for mv in by_source.values())
                    / len(by_source),
                    contributing_market_ids=tuple(
                        sorted(mv.market_id for mv in by_source.values())
                    ),
                )
            )
    return resolved, drop_reasons


def _one_thing(a: LongShotMover, b: LongShotMover) -> bool:
    """One market, one game, or one event asked about twice."""
    from app.utils.biggest_movers import is_the_same_thing

    return (
        a.market_id == b.market_id
        or (
            a.card.get("event_id") is not None
            and a.card["event_id"] == b.card.get("event_id")
        )
        or is_the_same_thing(a.card, b.card)
    )


def _called(group: TraitHit, rows: Sequence[LongShotMover]) -> Optional[str]:
    """What a card about this group alone is called, or None when it can't be called after it: the
    league that every row is in, or a name that every row prints."""
    names = [group.display_name]
    if group.trait == "league":
        league = league_name(group.key)
        if league is None or all(
            str(mv.card["known_league"]).lower() == group.key for mv in rows
        ):
            return league
        names = [league]
    elif group.trait == "title":
        # The guard stops after five words, also in the middle of a name, and passes over a colon.
        before = {mv.card["name"].partition(":")[0] for mv in rows}
        if len(before) == 1 and f"{same_words(names[0])} ".startswith(
            f"{same_words(*before)} "
        ):
            names = [*before]
        elif len(names[0].split()) == 5:
            return None
    else:
        # The guard knows them by a part of their name, which can be somebody else's as well.
        names.append(group.display_name.split()[-1])
    return next(
        (
            name
            for name in names
            if not (name[:1].islower() or _FORBIDDEN_COPY_RE.search(name))
            and all(
                re.search(rf"\b{re.escape(name)}\b", str(mv.subject)) for mv in rows
            )
        ),
        None,
    )


def _card_of(
    raw_movers: Sequence[LongShotMover], rule: _Rule
) -> RoundupMembers | RoundupRefusal:
    """The card and its collection from every answer whose two numbers are known."""
    blended, drop_reasons = _blend_cross_source_twins(raw_movers)
    # Rank BEFORE deduplication so a smaller sibling never masks a larger mover!
    ranked = sorted(
        (mv for mv in blended if mv.subject is not None and rule.holds(mv)),
        key=lambda mv: (-mv.gain_points, -mv.current_prob, mv.market_id),
    )
    movers: list[LongShotMover] = []
    for mv in ranked:
        if not any(_one_thing(mv, kept) for kept in movers):
            movers.append(mv)

    min_members = max(2, int(rule.min_members))
    if len(movers) < min_members:
        return RoundupRefusal(
            [
                ("insufficient_long_shot_movers", len(movers), int(rule.min_members)),
                *drop_reasons,
            ]
        )

    max_rows = max(2, int(rule.max_card_rows))

    def repair(
        allow_narrow: bool,
    ) -> tuple[Optional[list[LongShotMover]], Optional[TraitHit]]:
        return repair_lopsided_group(
            movers[:max_rows],
            fallback_pool=movers[max_rows:],
            traits=ALL_CALL_217_TRAITS,
            min_members=min_members,
            target_count=max_rows,
            allow_narrow=allow_narrow,
            id_fn=lambda mv: mv.market_id,
        )

    called: Optional[str] = None
    repaired, narrowed_to = repair(allow_narrow=True)
    if repaired is not None and narrowed_to is not None:
        called = _called(narrowed_to, repaired)
        if called is None:
            repaired, narrowed_to = repair(allow_narrow=False)
    if repaired is None:
        assert narrowed_to is not None
        return RoundupRefusal(
            [("lopsided_group_unrepairable", narrowed_to.trait, narrowed_to.key)]
        )
    # The repair puts its replacements at the end. The biggest climb stays first.
    shown = sorted(repaired, key=movers.index)
    if narrowed_to is not None:
        # The title names one group now, so nothing else may stand behind it.
        movers = shown
        card_title = _assert_clean_copy(f"{called} long shots waking up")
    else:
        card_title = "Long shots waking up"
    top = shown[0]
    context_line = (
        f"{top.subject}{'' if top.subject.endswith(('?', '.', '!')) else '.'} "
        f"The chance was {percent_text(top.prior_prob, top.prior_pct)} yesterday. "
        f"Now it is {percent_text(top.current_prob, top.current_pct)}, up {top.gain_points} points."
    )

    rows = {
        mv.market_id: {
            "market_id": mv.market_id,
            "name": mv.subject,
            "label": f"{mv.subject} · +{mv.gain_points} pts",
            "outcome": mv.outcome_name,
            "prior_percent": mv.prior_pct,
            # The website draws the bar from this, beside the percent.
            "probability": mv.shown[1],
            "rendered_percent": mv.current_pct,
            "delta_points": mv.gain_points,
            "delta_label": f"+{mv.gain_points} pts from {percent_text(mv.prior_prob, mv.prior_pct)}",
            "destination": market_destination(mv.market_id),
        }
        for mv in movers
    }
    members = {
        mv.market_id: movement_member(
            mv.card,
            title=mv.subject,
            answer=mv.outcome_name,
            percent=mv.current_pct,
            rendered_percent=mv.current_pct,
            start_percent=mv.prior_pct,
            delta_points=mv.gain_points,
            delta_label=f"+{mv.gain_points} pts from {percent_text(mv.prior_prob, mv.prior_pct)}",
        )
        for mv in movers
    }
    return RoundupMembers(
        # The card gives a row's words to the member at its place, so the ones with a row are first.
        members=[
            members[market_id]
            for market_id in dict.fromkeys([*(mv.market_id for mv in shown), *members])
        ],
        rows=[rows[mv.market_id] for mv in shown],
        footer=_assert_clean_copy(rule.footer),
        count_line=f"{len(movers)} movers",
        title=card_title,
        kicker="MOVERS · LAST 24 HOURS",
        revision_ids=list(
            dict.fromkeys(mid for mv in movers for mid in mv.contributing_market_ids)
        ),
        sections=(
            {
                "title": "Long shots waking up over the last 24 hours",
                "context_line": context_line,
                "member_ids": list(members),
                "members": list(members.values()),
                "visual_block": {
                    "form_id": "leader_bars",
                    "item_noun": "markets",
                    "initial_visible_limit": len(rows),
                    "items": list(rows.values()),
                },
            },
        ),
    )


def select_long_shot_movers(
    markets: Sequence[Mapping[str, Any]],
    *,
    now: Optional[datetime] = None,
    **rule: Any,
) -> RoundupMembers | RoundupRefusal:
    """The card from markets that bring every answer's ``prior_24h_probability``."""
    limits, at = _Rule(**rule), _coerce_utc(now)
    return _card_of(
        [
            mv
            for market in as_on_their_pages(markets)
            for mv in _movers_with_both_numbers(market, at, limits)
        ],
        limits,
    )


# --- from the database -------------------------------------------------------------------


async def _shortlist(db: Any, rule: _Rule, now: datetime) -> list[Any]:
    """The open markets with the largest climbs from a long shot's chance, by stored prices.

    Whether one was a long shot is decided later, from the numbers on its page. There a list can
    print less than the stored price, by as much as the fullest one allows.
    """
    from app.utils.biggest_movers import is_kept_off_discover

    gain = rule.min_gain_points / 100 - 1e-9
    listed = [
        each
        for each in await traded_markets(db, start=now - _DAY, now=now)
        if each.market.status == "open"
        and (each.market.volume or 0) >= rule.min_volume
        and each.market.volume_24h != 0
        and not is_kept_off_discover(
            {"name": each.market.name, "external_id": each.market.external_id}
        )
    ]
    hopeful = [
        a.id
        for each in listed
        for a in each.answers
        if a.price >= gain and each.can_be_told(a) and not has_a_wide_book(a)
    ]
    then = await stored_prices(db, hopeful, now - _DAY)

    def climb(each: Listed) -> float:
        before = ((float(a.price), then.get(int(a.id))) for a in each.answers)
        return max(
            (
                p - b
                for p, b in before
                if b is not None and b <= rule.max_prior_prob * _FULLEST_FIELD
            ),
            default=0.0,
        )

    climbed = sorted(
        (each for each in listed if climb(each) >= gain), key=climb, reverse=True
    )
    return await load_markets(db, leave_room(climbed, _SHORTLIST_LIMIT))


async def _movers_in(db: Any, rule: _Rule, now: datetime) -> list[LongShotMover]:
    """Every answer that a long shot's card can tell of, with the two numbers of its page."""
    from app.utils import biggest_movers as bm

    listed = await _shortlist(db, rule, now)
    # The same markets at the other venues, moved or not.
    copies = await bm.copies_elsewhere(db, listed, now)
    twins = {
        int(copy["id"])
        for copy in copies
        if copy["status"] == "open" and copy["settled_at"] is None
    } - {int(market.id) for market in listed}
    markets = [*listed, *await load_markets(db, sorted(twins))]
    pages = await pages_now(db, markets, now)
    ids = {int(market.id) for market in listed}
    wanted = {
        _twin_key(page.title, answer["name"])
        for market_id, page in pages.items()
        for answer in page.named()
        if market_id in ids
        and answer["percent"] >= whole_percent(rule.min_current_prob)
    }
    followed = {
        market_id: [
            a for a in page.named() if _twin_key(page.title, a["name"]) in wanted
        ]
        for market_id, page in pages.items()
    }
    read_at = {a["id"]: a["read_at"] for answers in followed.values() for a in answers}
    untraded = {
        a["id"] for answers in followed.values() for a in answers if a["untraded"]
    }
    candidates = await bm.movement_candidates(
        db, markets, pages, followed, start=now - _DAY, now=now, copies=copies
    )
    movers = []
    for candidate in as_on_their_pages(candidates):
        if (
            candidate["outcome_id"] in untraded
            or candidate["volume_24h"] == 0
            or not _passes_liquidity_guard(candidate, rule.min_volume)
            or bm.is_kept_off_discover(candidate)
        ):
            continue
        ends, _ = bm.both_ends(candidate, bm.BIGGEST_MOVERS_BY_WINDOW["today"], now)
        if ends is None and candidate["page_percent"] is None:
            continue
        told = ends or bm.BothEnds(0.0, 0.0, 0, 0, "", ())
        movers.append(
            _mover(
                candidate,
                candidate["outcome_name"],
                (told.start, told.now),
                (told.start_percent, told.now_percent),
                read_at=read_at[candidate["outcome_id"]],
                is_told=ends is not None,
            )
        )
    return movers


async def produce_long_shot_movers(
    db: Any,
    *,
    rule: Optional[Mapping[str, Any]] = None,
    now: Optional[datetime] = None,
) -> RoundupMembers | RoundupRefusal:
    limits = {
        key: value
        for key, value in (rule or {}).items()
        if key in _Rule.__dataclass_fields__
    }
    if isinstance(db, (list, tuple)):
        return select_long_shot_movers(db, now=now, **limits)
    from sqlalchemy.ext.asyncio import AsyncSession

    if not isinstance(db, AsyncSession):
        return RoundupRefusal(
            [("live_session_requires_history_bank", type(db).__name__)]
        )
    return _card_of(
        await _movers_in(db, _Rule(**limits), _coerce_utc(now)), _Rule(**limits)
    )


def load_candidate_definition(path: Path = CANDIDATE_LONG_SHOT_MOVERS_PATH) -> dict[str, Any]:
    defn = json.loads(path.read_text(encoding="utf-8"))
    validate_roundup_definition(defn)
    return defn


def load_candidate_eval_rows(
    path: Path = CANDIDATE_LONG_SHOT_MOVERS_ROWS_PATH,
) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def build_long_shot_movers_producer(
    defn: Optional[Mapping[str, Any]] = None,
) -> RoundupProducer:
    resolved = dict(defn) if defn is not None else load_candidate_definition()
    validate_roundup_definition(resolved)
    rule = dict(resolved.get("rule") or {})

    async def _produce(
        db: Any, now: Optional[datetime] = None
    ) -> RoundupMembers | RoundupRefusal:
        return await produce_long_shot_movers(db, rule=rule, now=now)

    return RoundupProducer(
        slug=str(resolved["slug"]),
        name=str(resolved["name"]),
        kind=str(resolved.get("kind") or "roundup"),
        category=str(resolved["category"]),
        section_title=str(resolved["section_title"]),
        footer=str(resolved["footer"]),
        produce=_produce,
        membership=str(resolved.get("membership") or PRODUCER_KIND_LONG_SHOT_MOVERS),
        relations=tuple(resolved["relations"]),
        level=str(resolved["level"]),
        rule=rule,
        tag=resolved.get("tag"),
        kicker=str(resolved.get("kicker") or "MOVERS · LAST 24 HOURS"),
        order=str(resolved.get("order") or "sequence"),
        score=float(resolved.get("score") or 91.0),
        enabled=(lambda: bool(resolved["enabled"])) if "enabled" in resolved else None,
    )


def compose_long_shot_movers_card_and_container(
    producer: RoundupProducer,
    members: RoundupMembers,
) -> tuple[dict[str, Any], dict[str, Any]]:
    feed_item = compose_roundup_feed_item(producer, members)
    container = compose_roundup_container(producer, members)
    if feed_item is None:
        raise ValueError("Expected non-empty RoundupMembers")
    context_line = str(members.sections[0].get("context_line") or "")
    feed_item["context_summary"] = context_line
    feed_item["data"]["roundup"]["context_line"] = context_line
    feed_item["data"]["roundup"]["subtitle"] = context_line
    feed_item["data"]["roundup"]["order"] = "sequence"
    container["context_line"] = context_line
    return feed_item, container


def build_long_shot_movers_grading_candidate(
    producer: RoundupProducer,
    members: RoundupMembers,
) -> dict[str, Any]:
    feed_item, _ = compose_long_shot_movers_card_and_container(producer, members)
    roundup = feed_item["data"]["roundup"]
    rows = list(roundup["rows"])
    best_row = min(rows, key=lambda r: abs(float(r["probability"]) - 0.5))
    return {
        "item_key": producer.slug,
        "kind": PRODUCER_KIND_LONG_SHOT_MOVERS,
        "kind_verdict": "serve",
        "licence_status": "HELD",
        "reader_reachable": False,
        "proposed_card": {
            "slug": producer.slug,
            "title": feed_item["data"]["title"],
            "kicker": roundup["kicker"],
            "context_line": roundup["context_line"],
            "rows": rows,
            "footer": roundup["footer"],
        },
        "best_single": {
            "id": int(best_row["market_id"]),
            "name": str(best_row["label"]),
            "subject": str(best_row["outcome"]),
            "rendered_percent": int(best_row["rendered_percent"]),
        },
    }

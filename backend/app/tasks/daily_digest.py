"""Daily digest email: top movers, interesting markets, resolved predictions.

Sends a morning email to opted-in users summarizing what's happening
on Bain Luck. Uses Gmail API via the same OAuth2 setup as bug notifications.
"""

import logging
import re
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload

from app.models.models import FuturesMarket, FuturesOutcome
from app.utils.browse_ranking import browse_template_key, is_browse_intraday_up_or_down
from app.utils.feed_market_quality import classify_market_quality, is_daily_direction_filler
from app.utils.market_display_name import clean_market_display_name, futures_reader_name
from app.tasks.bug_notifications import _send_gmail, _generate_email_body

logger = logging.getLogger(__name__)
_PT_TZ = ZoneInfo("America/Los_Angeles")

#: Lines printed in each part, and how many markets are read to find them.
_PRINTED = 5
_MOVERS_READ = 40
_RESOLVING_READ = 400

#: "Spread: Harbor City (-2.5)", "Harbor City vs. Bay Town: O/U 2.5".
_BETTING_LINE_RE = re.compile(
    r"\bspread\s*:|\bhandicap\s*:|\bmoneyline\b|\bo/u\b|\bover/under\b", re.IGNORECASE
)
#: A price target as the venue writes it: "↑ $800", "↓ $690".
_ARROWS = {"↑": "Rises to", "↓": "Falls to"}


def _format_digest_pt(dt: datetime | None) -> str:
    """Format a digest timestamp in Pacific Time ending with ``PT``."""
    if dt is None:
        return "soon"
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    dt_pt = aware.astimezone(_PT_TZ)
    return f"{dt_pt.strftime('%b')} {dt_pt.day}, {dt_pt.strftime('%I:%M %p').lstrip('0')} PT"


async def _markets(db: AsyncSession, *conditions, order_by=(), limit: int | None = None) -> list:
    """The markets with what the rules below read, and nothing more."""
    result = await db.execute(
        select(FuturesMarket)
        .options(
            load_only(
                FuturesMarket.name,
                FuturesMarket.source,
                FuturesMarket.external_id,
                FuturesMarket.sport_id,
                FuturesMarket.event_id,
                FuturesMarket.group_id,
                FuturesMarket.llm_sport_category,
                FuturesMarket.resolution_date,
                raiseload=True,
            ),
            selectinload(FuturesMarket.outcomes).load_only(FuturesOutcome.name, raiseload=True),
        )
        .where(*conditions)
        .order_by(*order_by)
        .limit(limit)
    )
    return list(result.scalars().unique().all())


def _worth_printing(market) -> bool:
    """The rules the site already has: no single game and no betting line on one, no
    price up-or-down window, nothing Discover holds back or ranks last as filler."""
    from app.routes.futures import _movers_is_single_game

    name = market.name or ""
    if (
        _BETTING_LINE_RE.search(name)
        or is_daily_direction_filler(name)
        or is_browse_intraday_up_or_down(name)
        or _movers_is_single_game(market)
    ):
        return False
    quality = classify_market_quality(
        market_name=name,
        sport_category=market.llm_sport_category,
        outcome_names=[outcome.name for outcome in market.outcomes if outcome.name],
        external_id=market.external_id,
        status="open",
    )
    return quality.quality_class not in ("suppress", "low_quality")


def _plain_outcome(name: str) -> str:
    """"↓ $690" as words; any other name as it is."""
    words = _ARROWS.get(name[:1])
    return f"{words} {name[1:].strip()}" if words else name


def _move_in_words(change: float) -> str:
    """0.313 as "up 31 points". Empty when it rounds to nothing."""
    points = round(abs(change) * 100)
    if not points:
        return ""
    return f"{'up' if change > 0 else 'down'} {points} point{'' if points == 1 else 's'}"


async def _biggest_movers(db: AsyncSession) -> list[dict]:
    """The site's own movers list, `/api/futures/movers`: every venue's move is dated,
    and a settled market or a game is not on it (#12658, #14183)."""
    from app.routes.futures import build_and_cache_movers

    rows = (await build_and_cache_movers(24, _MOVERS_READ, db))["movers"]
    ids = [row["market_id"] for row in rows]
    markets = {market.id: market for market in await _markets(db, FuturesMarket.id.in_(ids))}
    movers = []
    for row in rows:
        market = markets.get(row["market_id"])
        if (
            market is None
            or not 0.05 < row["current_probability"] < 0.95
            or not _move_in_words(row["probability_change_24h"])
            or not _worth_printing(market)
        ):
            continue
        movers.append({
            "outcome": _plain_outcome(row["name"]),
            "market": clean_market_display_name(futures_reader_name(market)),
            "probability": row["current_probability"],
            "change": row["probability_change_24h"],
            "source": market.source,
        })
    return movers[:_PRINTED]


async def _resolving_soon(db: AsyncSession, now: datetime) -> list[dict]:
    """Of the markets that close within a day, the most traded, one of a kind, by time."""
    markets = await _markets(
        db,
        FuturesMarket.status == "open",
        FuturesMarket.event_id.is_(None),
        FuturesMarket.settled_at.is_(None),
        FuturesMarket.resolution_date.between(now, now + timedelta(hours=24)),
        order_by=(FuturesMarket.volume_24h.desc().nulls_last(), FuturesMarket.id),
        limit=_RESOLVING_READ,
    )
    picked: dict[str, FuturesMarket] = {}
    for market in markets:
        kind = browse_template_key(market)
        if kind not in picked and _worth_printing(market):
            picked[kind] = market
        if len(picked) == _PRINTED:
            break
    return [
        {
            "name": clean_market_display_name(futures_reader_name(market)),
            "resolves": _format_digest_pt(market.resolution_date),
            "source": market.source,
        }
        for market in sorted(picked.values(), key=lambda market: market.resolution_date)
    ]


async def build_digest_content(db: AsyncSession) -> dict:
    """Build the daily digest data: top movers and markets resolving soon."""
    now = datetime.now(timezone.utc)
    return {
        "movers": await _biggest_movers(db),
        "resolving": await _resolving_soon(db, now),
        "date": now.astimezone(_PT_TZ).strftime("%A, %B %d"),
    }


def format_digest_html(digest: dict) -> str:
    """Format the digest data into an HTML email body."""
    movers_html = ""
    for m in digest["movers"]:
        direction = "📈" if m["change"] > 0 else "📉"
        change_words = _move_in_words(m["change"])
        prob_pct = f"{m['probability']*100:.0f}%"
        movers_html += f"""
        <tr>
            <td style="padding: 8px 0; border-bottom: 1px solid #f0f0f0;">
                <div style="font-size: 14px; font-weight: 600; color: #1a1a1a;">{direction} {m['outcome']}</div>
                <div style="font-size: 12px; color: #6b7280; margin-top: 2px;">{m['market']}</div>
            </td>
            <td style="padding: 8px 0; border-bottom: 1px solid #f0f0f0; text-align: right; white-space: nowrap;">
                <div style="font-size: 16px; font-weight: 800; font-family: monospace; color: #1a1a1a;">{prob_pct}</div>
                <div style="font-size: 11px; color: {'#16a34a' if m['change'] > 0 else '#dc2626'}; font-weight: 600;">{change_words}</div>
            </td>
        </tr>"""

    resolving_html = ""
    for r in digest["resolving"]:
        resolving_html += f"""
        <tr>
            <td style="padding: 6px 0; border-bottom: 1px solid #f0f0f0;">
                <div style="font-size: 13px; color: #1a1a1a;">{r['name']}</div>
            </td>
            <td style="padding: 6px 0; border-bottom: 1px solid #f0f0f0; text-align: right; font-size: 12px; color: #6b7280;">
                {r['resolves']}
            </td>
        </tr>"""

    return f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; max-width: 520px; margin: 0 auto; color: #1a1a1a;">
        <div style="text-align: center; padding: 24px 0 16px;">
            <div style="font-size: 32px;">🍀</div>
            <h1 style="font-size: 20px; font-weight: 800; margin: 8px 0 4px;">Bain Luck Daily</h1>
            <p style="font-size: 13px; color: #6b7280; margin: 0;">{digest['date']}</p>
        </div>

        {'<div style="margin: 16px 0;"><h2 style="font-size: 14px; font-weight: 700; color: #1a1a1a; margin: 0 0 8px; text-transform: uppercase; letter-spacing: 0.5px;">Biggest Movers (24h)</h2><table style="width: 100%; border-collapse: collapse;">' + movers_html + '</table></div>' if movers_html else ''}

        {'<div style="margin: 16px 0;"><h2 style="font-size: 14px; font-weight: 700; color: #1a1a1a; margin: 0 0 8px; text-transform: uppercase; letter-spacing: 0.5px;">Resolving Soon</h2><table style="width: 100%; border-collapse: collapse;">' + resolving_html + '</table></div>' if resolving_html else ''}

        <div style="text-align: center; padding: 24px 0;">
            <a href="https://bainluck.com" style="display: inline-block; background: #1a1a1a; color: white; padding: 12px 32px; border-radius: 10px; text-decoration: none; font-size: 14px; font-weight: 700;">Open Bain Luck</a>
        </div>

        <p style="font-size: 11px; color: #9ca3af; text-align: center; margin-top: 16px;">
            You're receiving this because you opted in on Bain Luck.
            <a href="https://bainluck.com/preferences" style="color: #6b7280;">Manage preferences</a>
        </p>
    </div>
    """


async def send_daily_digest(db: AsyncSession, to_email: str) -> bool:
    """Build and send the daily digest to a single recipient."""
    try:
        digest = await build_digest_content(db)

        if not digest["movers"] and not digest["resolving"]:
            logger.info("No digest content to send")
            return False

        html = format_digest_html(digest)
        subject = f"🍀 Bain Luck Daily — {digest['date']}"

        return _send_gmail(to_email=to_email, subject=subject, body_html=html)
    except Exception as e:
        logger.error("Failed to build/send daily digest: %s", e)
        return False

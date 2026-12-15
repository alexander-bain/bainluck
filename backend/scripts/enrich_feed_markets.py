#!/usr/bin/env python3
"""Enrich the exact markets that appear in the feed right now."""
import asyncio
import logging
import sys
from pathlib import Path

import httpx

from sqlalchemy import select, update

# notice 39 / #4642: name this probe on the wire. The insert makes
# `app` importable when the script is run directly from anywhere.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.llm_request import complete_chat  # noqa: E402
from app.tasks.base import get_task_session  # noqa: E402
from app.tasks.enrich_markets import _fetch_pexels_image, _extract_image_keywords  # noqa: E402
from app.utils.agent_origin import tagged  # noqa: E402
from app.utils.async_llm import run_llm_off_loop  # noqa: E402
from app.utils.image_dimensions import delivered_dimensions  # noqa: E402

API_BASE = "https://api.bainluck.com"


def _write_hook(client, prompt: str) -> str:
    response = complete_chat(
        "hooks",
        client,
        messages=[{"role": "user", "content": prompt}],
        max_output_tokens=150,
        temperature=0.7,
    )
    return response.choices[0].message.content.strip().strip('"\'')


async def get_feed_market_ids():
    """Fetch feed and extract futures market IDs."""
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(f"{API_BASE}/api/feed", params={"limit": 200}, headers=tagged(f"{API_BASE}/api/feed"))
        data = resp.json()
        ids = []
        for item in data.get("items", []):
            if item["type"] == "futures":
                ids.append(item["data"]["id"])
        return ids

async def enrich_specific(market_ids):
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.llm import _get_client

    client = _get_client()
    stats = {"images": 0, "hooks": 0}

    async with get_task_session() as session:
        result = await session.execute(
            select(FuturesMarket).where(FuturesMarket.id.in_(market_ids))
        )
        markets = result.scalars().all()
        print(f"Enriching {len(markets)} feed markets")

        for market in markets:
            if not market.image_url:
                query = _extract_image_keywords(market.name, market.llm_sport_category)
                if query.strip():
                    picked = await _fetch_pexels_image(query)
                    if picked:
                        url, source_w, source_h = picked
                        delivered = delivered_dimensions(url, source_w, source_h)
                        width, height = delivered if delivered else (None, None)
                        await session.execute(
                            update(FuturesMarket).where(FuturesMarket.id == market.id)
                            .values(
                                image_url=url,
                                image_width=width,
                                image_height=height,
                            )
                        )
                        stats["images"] += 1
                    await asyncio.sleep(0.5)

            if not market.hook_description and client:
                outcomes = (await session.execute(
                    select(FuturesOutcome.name, FuturesOutcome.current_probability, FuturesOutcome.opening_probability)
                    .where(FuturesOutcome.market_id == market.id)
                    .order_by(FuturesOutcome.rank.asc().nullslast()).limit(5)
                )).all()
                if outcomes:
                    board = "; ".join(f"{o.name}" for o in outcomes[:3])
                    try:
                        prompt = (
                            "Write 1-2 sentences (max 250 chars) explaining WHY this market matters right now. "
                            "Write like a journalist. NEVER mention percentages.\n"
                            f"Market: {market.name}\nTop outcomes: {board}\nHook:"
                        )
                        hook = await run_llm_off_loop(_write_hook, client, prompt)
                        await session.execute(
                            update(FuturesMarket).where(FuturesMarket.id == market.id)
                            .values(hook_description=hook[:500])
                        )
                        stats["hooks"] += 1
                    except Exception as e:
                        print(f"  Hook error: {e}")

        await session.commit()
    print(f"Done: {stats}")

async def main():
    ids = await get_feed_market_ids()
    print(f"Feed has {len(ids)} futures markets")
    await enrich_specific(ids)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())

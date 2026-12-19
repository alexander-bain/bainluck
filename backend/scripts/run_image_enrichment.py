#!/usr/bin/env python3
"""Enrich ALL open markets missing images/hooks — not just recent ones."""
import asyncio
import logging
import sys
from pathlib import Path

from sqlalchemy import select, update, or_

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.llm_request import complete_chat  # noqa: E402
from app.tasks.base import get_task_session  # noqa: E402
from app.tasks.enrich_markets import _fetch_pexels_image, _extract_image_keywords  # noqa: E402
from app.utils.async_llm import run_llm_off_loop  # noqa: E402
from app.utils.image_dimensions import delivered_dimensions  # noqa: E402


def _write_hook(client, prompt: str) -> str:
    response = complete_chat(
        "hooks",
        client,
        messages=[{"role": "user", "content": prompt}],
        max_output_tokens=50,
        temperature=0.7,
    )
    return response.choices[0].message.content.strip().strip('"\'')


async def enrich_all():
    from app.models.models import FuturesMarket, FuturesOutcome
    from app.services.llm import _get_client

    stats = {"images": 0, "hooks": 0, "total": 0}
    client = _get_client()

    async with get_task_session() as session:
        result = await session.execute(
            select(FuturesMarket)
            .where(
                FuturesMarket.status == "open",
                or_(
                    FuturesMarket.image_url.is_(None),
                    FuturesMarket.hook_description.is_(None),
                ),
            )
            .limit(500)
        )
        markets = result.scalars().all()
        print(f"Found {len(markets)} markets needing enrichment")

        for i, market in enumerate(markets):
            stats["total"] += 1
            if i % 25 == 0:
                print(f"  Processing {i}/{len(markets)}...")

            if not market.image_url:
                query = _extract_image_keywords(market.name, market.llm_sport_category)
                if query.strip():
                    picked = await _fetch_pexels_image(query)
                    if picked:
                        url, source_w, source_h = picked
                        delivered = delivered_dimensions(url, source_w, source_h)
                        width, height = delivered if delivered else (None, None)
                        await session.execute(
                            update(FuturesMarket)
                            .where(FuturesMarket.id == market.id)
                            .values(
                                image_url=url,
                                image_width=width,
                                image_height=height,
                            )
                        )
                        stats["images"] += 1

            if not market.hook_description and client:
                outcome_result = await session.execute(
                    select(FuturesOutcome.name, FuturesOutcome.current_probability)
                    .where(FuturesOutcome.market_id == market.id)
                    .order_by(FuturesOutcome.rank.asc().nullslast())
                    .limit(3)
                )
                outcomes = outcome_result.all()
                if outcomes:
                    leader = outcomes[0]
                    prob = f"{int((leader.current_probability or 0) * 100)}%"
                    try:
                        prompt = (
                            "Write ONE sentence (max 100 chars) about this prediction market. "
                            f"Be specific.\nMarket: {market.name}\nLeader: {leader.name} at {prob}\nHook:"
                        )
                        hook = await run_llm_off_loop(_write_hook, client, prompt)
                        await session.execute(
                            update(FuturesMarket)
                            .where(FuturesMarket.id == market.id)
                            .values(hook_description=hook[:300])
                        )
                        stats["hooks"] += 1
                    except Exception as e:
                        print(f"  Hook error: {e}")

            await asyncio.sleep(0.3)

            if i % 50 == 49:
                await session.commit()
                print(f"  Committed batch at {i+1}")

        await session.commit()

    print(f"Done: {stats}")

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(enrich_all())

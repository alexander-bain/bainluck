"""Optional, directly quoted score cutoffs on an existing film comparison."""

import re
from datetime import datetime, timedelta

from app.utils.discover_comparison_inputs import (
    Record,
    identifier,
    instant,
    probability,
)


def shared_score_lines(
    card: Record, parents: list[Record], now: datetime
) -> list[dict]:
    """Only after the ladder builder accepts the full curves and the feed binds
    their parents. Never add a film, drop a row or interpolate a missing price.
    """
    if (
        card["source"] != "kalshi"
        or card["category"] != "entertainment"
        or card.get("measure") != "rotten tomatoes score"
    ):
        return []
    ids, tickers, outcomes = set(), set(), set()
    curves = []
    for subject, market in zip(card["rows"], parents, strict=True):
        mid, ticker = identifier(market), market.get("external_id")
        if (
            not isinstance(ticker, str)
            or not re.fullmatch(r"KXRT-[A-Z0-9]+", ticker)
            or ticker in tickers
            or mid in ids
            or mid != subject["market_id"]
            or market["name"] != f'{subject["name"]} · Rotten Tomatoes score'
        ):
            return []
        tickers.add(ticker)
        ids.add(mid)
        prices = {}
        for leg in market["outcomes"]:
            match = re.fullmatch(r"Above (0|[1-9][0-9]?)", leg["name"])
            oid = identifier(leg)
            if (
                not match
                or leg.get("external_id") != f"{ticker}-{match[1]}"
                or oid in outcomes
            ):
                return []
            outcomes.add(oid)
            stamp, price = instant(leg.get("last_updated")), probability(leg)
            bid, ask = leg.get("current_yes_bid"), leg.get("current_yes_ask")
            if (
                not stamp
                or not now - timedelta(days=1) < stamp <= now
                or price is None
                or bid is None
                or ask is None
                or not 0 < bid <= price <= ask < 1
                or ask - bid > 0.10 + 1e-12
            ):
                continue
            # Critics' scores are integers. Above 79 means at least 80.
            minimum = int(match[1]) + 1
            prices[minimum] = (
                stamp,
                {"market_id": mid, "outcome_id": oid, "probability": price},
            )
        curves.append(prices)
    lines = []
    for minimum in sorted(set.intersection(*(set(c) for c in curves))):
        oldest = min(c[minimum][0] for c in curves)
        lines.append(
            {
                "minimum": minimum,
                "oldest_quote": oldest.isoformat(),
                "expires_at": min(
                    instant(card["expires_at"]), oldest + timedelta(days=1)
                ).isoformat(),
                "prices": [c[minimum][1] for c in curves],
            }
        )
    return lines

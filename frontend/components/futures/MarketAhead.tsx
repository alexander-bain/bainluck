"use client";

import useSWR from "swr";
import { fetchFuturesMarket } from "@/lib/api";
import { VERIFIED_TITLE } from "@/lib/verifiedTitleDetail";

/**
 * #11932: reads a market while its page is still on the way. Same key and same read as
 * `app/futures/[id]/page.tsx`, so the page finds the answer, or joins the request that is out,
 * and asks nothing of its own. A market read earlier is on screen at once and read again.
 */
export default function MarketAhead({ marketId }: { marketId: number }) {
  useSWR(
    ["futures-market", marketId, VERIFIED_TITLE],
    () => fetchFuturesMarket(marketId, { representation: VERIFIED_TITLE }),
    // Mounted above SWRProvider, so its settings are repeated here.
    { dedupingInterval: 5000, revalidateOnFocus: false, revalidateOnReconnect: false, shouldRetryOnError: false },
  );
  return null;
}

"use client";

import useSWR from "swr";

import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import PairwiseTab from "@/components/admin/discover/PairwiseTab";
import { fetchDiscoverDebug } from "@/components/admin/discover/api";

/**
 * Two cards that are in Discover now: which is better? If Discover's order cannot
 * be read, the server picks the pairs, so grading never waits on it.
 */
export default function PairsView() {
  const { secret } = useAdminAuth();
  const { data, error } = useSWR(["discover-quality", secret], ([, token]) => fetchDiscoverDebug(token));

  if (!data && !error) return <p className="text-sm text-text-muted">Loading…</p>;
  return <PairwiseTab debugItems={data?.debug_items} />;
}

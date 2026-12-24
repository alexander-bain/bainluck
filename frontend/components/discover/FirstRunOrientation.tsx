"use client";

import { lazy, Suspense, useSyncExternalStore } from "react";
import { useSearchParams } from "next/navigation";
import ErrorBoundary from "@/components/ErrorBoundary";
import { kitPreview } from "@/lib/discover/kitPreview";
import { BRAND_TAGLINE } from "@/lib/brandCopy";

// The loaded feed mounts this slot for every reader, even when the first-run
// line is hidden. Keep comparisons outside both the orientation condition and
// the ranked card list so they never change impression indices or paging.
const ComparisonShelf = lazy(() => import("./comparisons/ComparisonShelf"));

function Comparisons() {
  const kit = useSearchParams()?.get("kit");
  const preview = useSyncExternalStore(kitPreview.subscribe, kitPreview.isOn, () => false);
  const publicRollout = process.env.NEXT_PUBLIC_DISCOVER_COMPARISONS === "1";
  if (kit === "0" || (!publicRollout && !preview)) return null;
  return <ComparisonShelf preview={!publicRollout} />;
}

export default function DiscoverFeedIntro({ visible }: { visible: boolean }) {
  return (
    <>
      <FirstRunOrientation visible={visible} />
      <ErrorBoundary fallback={<></>}>
        <Suspense fallback={null}><Comparisons /></Suspense>
      </ErrorBoundary>
    </>
  );
}

/**
 * Queue 309 Item 1 — one quiet line between the Discover header and the feed,
 * for a first-run anonymous reader only. It answers "what ARE these numbers?"
 * before the reader has to infer it from a grid of percentages.
 *
 * Presentational on purpose: the cohort decision and its persistence live in
 * lib/discoverFirstRun.ts and the page, never in here. There is no dismiss
 * affordance and no timer — the line is spent by engagement, not by waiting.
 */
function FirstRunOrientation({ visible }: { visible: boolean }) {
  if (!visible) return null;
  return (
    <div className="max-w-content mx-auto px-4 pt-3" data-testid="discover-orientation">
      <p className="text-[12px] leading-relaxed text-text-muted">{BRAND_TAGLINE}</p>
    </div>
  );
}

import { ImageResponse } from "next/og";
import { UnfurlCard, accentFor } from "@/components/og/UnfurlCard";
import { buildCollectionShareDescription, collectionHasGames } from "@/lib/collectionShareCopy";
import { collectionShareRows } from "@/lib/collectionShareRows";
import { fetchCollection } from "@/lib/collections";
import { unfurlImageOptions } from "@/lib/unfurlImageCache";

export const runtime = "edge";
export const alt = "Bain Luck collection games and markets";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default async function Image({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  let title = "Collection";
  let subtitle: string | null = null;
  let verdict = "This collection is temporarily unavailable.";
  let category: string | null = null;
  // The set's first rows and the time they were read; a sentence only when there are none (#13103).
  let shared: ReturnType<typeof collectionShareRows> = { rows: [], note: null };
  try {
    const hub = await fetchCollection(slug, AbortSignal.timeout(2500));
    title = hub.title ?? title;
    if (hub.state === "published") {
      shared = collectionShareRows(hub);
      subtitle = hub.edition;
      category = hub.edition?.startsWith("NFL") ? "football" : collectionHasGames(hub) ? "baseball" : null;
      if (collectionHasGames(hub)) {
        verdict = hub.note ?? "Explore games, results and related markets.";
      } else {
        verdict = buildCollectionShareDescription(hub, {
          unavailableFallback: verdict,
          gameDefaultSuffix: "Explore games, results and related markets.",
          isCardImage: true,
        });
      }
    } else verdict = hub.note ?? verdict;
  } catch { /* an unavailable read makes no claim about existence */ }
  // Three rows fill the picture: the edition line gives its room to them, so the date stands apart below.
  const words = shared.rows.length > 0 ? { subtitle: null, verdict: null } : { subtitle, verdict };
  // Membership, publication and edition copy can change without a deploy.
  return new ImageResponse(<UnfurlCard eyebrow="Collection" title={title} {...shared} {...words} accent={accentFor(category)} />, unfurlImageOptions(size, "moving"));
}

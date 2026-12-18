import type { Metadata } from "next";
import type { ReactNode } from "react";
import { APP_STORE_CAMPAIGNS, smartAppBannerContent } from "@/lib/brandCopy";
import { buildCollectionShareDescription } from "@/lib/collectionShareCopy";
import { containerPath } from "@/lib/collections";
import { getSiteUrl } from "@/lib/siteUrl";
import { loadServerCollection, loadServerLiveCollection } from "./serverCollection";

type ContainerPageProps = { params: { slug: string } };

export async function generateMetadata({ params }: ContainerPageProps): Promise<Metadata> {
  const path = containerPath(params.slug);
  let title = "Collection";
  let description = "This collection is temporarily unavailable. Please try again.";
  let unavailable = false;
  if (path) {
    // A shared link names only a fresh public container. A transient read
    // failure keeps a neutral identity without claiming it does not exist.
    const hub = await loadServerCollection(params.slug);
    const liveCollection =
      !hub || hub.state === "unavailable"
        ? await loadServerLiveCollection(params.slug)
        : null;
    if (liveCollection) {
      title = liveCollection.title;
      description =
        liveCollection.caption ??
        `${liveCollection.market_count} markets in ${liveCollection.title}.`;
      unavailable = false;
    } else if (hub) {
      if (hub.title) title = hub.title;
      description = buildCollectionShareDescription(hub, {
        unavailableFallback: description,
        gameDefaultSuffix: "Explore games, results and related markets.",
      });
      unavailable = hub.state !== "published";
    }
  } else unavailable = true;
  const socialTitle = `${title} | Bain Luck`;
  const images = path ? [{ url: `${path}/opengraph-image`, width: 1200, height: 630, alt: title }] : [];
  const containerUrl = path ? `${getSiteUrl()}${path}` : null;
  return {
    title, description,
    ...(path ? { alternates: { canonical: path } } : {}),
    ...(containerUrl
      ? {
          other: {
            "apple-itunes-app": smartAppBannerContent(
              APP_STORE_CAMPAIGNS.bannerCollectionPage,
              containerUrl,
            ),
          },
        }
      : {}),
    openGraph: { title: socialTitle, description, type: "website", images: images, ...(path ? { url: path } : {}) },
    twitter: { card: "summary_large_image", title: socialTitle, description, images: images },
    ...(unavailable ? { robots: { index: false, follow: true } } : {}),
  };
}

export default function ContainerLayout({ children }: { children: ReactNode }) {
  return <>{children}</>;
}
